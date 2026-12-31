from datetime import datetime, timedelta
from secrets import token_urlsafe
from uuid import uuid4

from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.utils import timezone

from core.roles import DIRECTOR, PLANNER
from .management_api import usage
from .models import AccountSessionState, ConnectionPeriod, User
from .session_services import revoke_session_if_current
from .testing import force_session


class ManagementTests(TestCase):
    url = "/api/v1/accounts/"

    def setUp(self):
        self.admin = User.objects.create_user("DEMO-AZIZ-admin", "DEMO-AZIZ-admin@example.test",
                                              is_superuser=True, is_staff=True)
        self.user = User.objects.create_user("DEMO-AZIZ-user", "DEMO-AZIZ-user@example.test")
        self.access = f"{self.url}{self.user.pk}/access/"
        self.password_url = f"{self.url}{self.user.pk}/password/"
        self.role = Group.objects.get_or_create(name=PLANNER)[0]
        force_session(self.client, self.admin)

    def post(self, url, data, status=200):
        response = self.client.post(url, data, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:300])
        return response

    def row(self, month="2026-12"):
        response = self.client.get(self.url, {"month": month})
        self.assertEqual(response.status_code, 200)
        return next(r for r in response.json()["results"] if r["id"] == self.user.pk)

    def test_protected_routes(self):
        self.post(f"{self.url}{self.admin.pk}/access/", {"active": False}, 403)
        self.user.groups.add(Group.objects.get_or_create(name=DIRECTOR)[0])
        force_session(self.client, self.user)
        for _ in range(2):
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.post(self.url, {}, 403)
            self.post(self.access, {"active": False}, 403)
            self.client.logout()

    def test_reset_revokes_only_employee_session(self):
        employee = Client()
        self.user.groups.add(self.role)
        force_session(employee, self.user)
        password = " " + token_urlsafe(24) + " "
        response = self.post(self.password_url, dict(password1=password, password2=password), 204)
        self.assertEqual(response.content, b"")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(password))
        self.assertEqual(employee.get("/api/v1/me/").status_code, 403)
        self.assertEqual(self.row()["roles"], [PLANNER])
        self.assertFalse(self.row()["online"])

    def test_reset_validation_preserves_session_and_password(self):
        force_session(Client(), self.user)
        password = token_urlsafe(24)
        for bad in ({}, {"password1": password}, dict(password1=password, password2="different"),
                    dict(password1="123", password2="123"), dict(password1=None, password2=None),
                    dict(password1=password, password2=password, active=True)):
            self.post(self.password_url, bad, 400)
        self.assertTrue(self.row()["online"])
        self.assertEqual(User.objects.get(pk=self.user.pk).password, self.user.password)

    def test_reset_requires_admin_and_csrf_and_protects_staff(self):
        password = token_urlsafe(24)
        data = dict(password1=password, password2=password)
        self.post(f"{self.url}{self.admin.pk}/password/", data, 403)
        self.post(f"{self.url}0/password/", data, 404)
        self.assertEqual(self.client.get(self.password_url).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        force_session(strict, self.admin)
        self.assertEqual(strict.post(self.password_url, data, content_type="application/json").status_code, 403)
        force_session(self.client, self.admin)
        staff = User.objects.create_user("DEMO-AZIZ-staff", "DEMO-AZIZ-staff@example.test", is_staff=True)
        self.post(f"{self.url}{staff.pk}/password/", data, 403)
        force_session(self.client, staff)
        self.post(self.password_url, data, 403)
        self.client.logout()
        self.post(self.password_url, data, 403)

    def test_reset_keeps_suspended_user_inactive(self):
        self.post(self.access, {"active": False})
        password = token_urlsafe(24)
        self.post(self.password_url, dict(password1=password, password2=password), 204)
        self.assertFalse(self.row()["active"])

    def test_creation_and_permissions(self):
        password = token_urlsafe(26)
        payload = dict(username="DEMO-AZIZ-new", email="DEMO-AZIZ-new@example.test",
                       password1=password, password2=password, roles=[PLANNER])
        self.post(self.url, dict(payload, password2="different"), 400)
        self.post(self.url, dict(payload, is_staff=True), 400)
        self.post(self.url, dict(payload, roles=["other"]), 400)
        response = self.post(self.url, payload, 201)
        self.assertEqual(list(response.json()), ["id"])
        employee = User.objects.get(pk=response.json()["id"])
        self.assertTrue(employee.check_password(password))
        self.assertFalse(employee.is_staff or employee.is_superuser)
        self.assertTrue(employee.groups.filter(name=PLANNER).exists())
        self.post(self.url, dict(payload, username="DEMO-AZIZ-duplicate"), 400)
        self.assertNotIn(password, self.client.get(self.url).content.decode())

    def test_roles_and_deactivation(self):
        extra = Group.objects.create(name="DEMO-AZIZ-tech")
        self.user.groups.add(extra)
        self.post(self.access, {"roles": [PLANNER]})
        self.assertEqual(self.row()["roles"], [PLANNER])
        self.post(self.access, {"roles": []})
        self.assertTrue(self.user.groups.filter(pk=extra.pk).exists())
        self.post(self.access, {"active": "false"}, 400)
        now = timezone.now()
        AccountSessionState.objects.create(user=self.user, authenticated_at=now - timedelta(minutes=2),
                                           last_activity_at=now)
        self.assertTrue(self.row()["online"])
        self.post(self.access, {"active": False})
        self.assertFalse(AccountSessionState.objects.filter(user=self.user).exists())
        self.post(self.access, {"active": True})
        row = self.row()
        self.assertTrue(row["active"])
        self.assertFalse(row["online"])
        self.assertGreaterEqual(row["seconds"]["total"], 120)

    def test_midnight_replacement_logout_and_timeout(self):
        start = timezone.make_aware(datetime(2020, 11, 30, 23, 50))
        state = AccountSessionState.objects.create(user=self.user, authenticated_at=start, last_activity_at=start)
        state.generation = uuid4()
        state.authenticated_at = state.last_activity_at = start + timedelta(minutes=15)
        state.save()
        times = usage(start + timedelta(minutes=20), "2020-12")
        self.assertEqual(times[self.user.pk], {"today": 600, "month": 600, "total": 1200})
        self.assertTrue(revoke_session_if_current(user_id=self.user.pk, generation=state.generation))
        self.assertEqual(self.user.connections.count(), 2)
        self.assertFalse(ConnectionPeriod.objects.filter(user=self.user, closed_at=None).exists())
        self.assertEqual(self.row("2020-11")["seconds"]["month"], 600)
        self.assertEqual(self.row("2020-12")["seconds"]["month"], 2100)

    def test_absolute_deadline(self):
        start = timezone.make_aware(datetime(2020, 11, 1, 9))
        AccountSessionState.objects.create(user=self.user, authenticated_at=start,
                                           last_activity_at=start + timedelta(hours=7, minutes=59))
        self.assertEqual(self.row()["seconds"]["total"], 28800)
        self.assertFalse(self.row()["online"])
        self.assertEqual(self.client.get(self.url, {"month": "2026-13"}).status_code, 400)
