from secrets import token_urlsafe
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from accounts.testing import force_session
from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.db import IntegrityError, connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import NoReverseMatch, reverse

from core.roles import ALL_ROLES, DATA_ENTRY, DISPATCHER, PLANNER

from .models import User
from .test_migrations import historical_schema


def legacy_admin(test):
    # Schema 0001 predates the session table. Only exercise historical email behavior here.
    middleware = [m for m in settings.MIDDLEWARE if m != "accounts.session_http.AuthorityMiddleware"]
    @override_settings(MIDDLEWARE=middleware)
    @historical_schema
    def run(self):
        authority = SimpleNamespace(user_id=self.admin.pk, generation=uuid4(), authenticated_at=timezone.now())
        with patch("accounts.admin_site._replace_locked_authority", return_value=authority):
            test(self)
    run.legacy = True
    return run


class AccountAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.secret = token_urlsafe(24)
        cls.admin = User.objects.create_superuser(
            username="DEMO-AZIZ-admin", email="DEMO-AZIZ-admin@example.test", password=cls.secret,
        )
        cls.employee = User.objects.create_user(
            username="DEMO-AZIZ-employee", email="DEMO-AZIZ-old@example.test",
        )
        cls.group = Group.objects.create(name="DEMO-AZIZ-group")
        cls.roles = {name: Group.objects.create(name=name) for name in ALL_ROLES}
        cls.permissions = list(Permission.objects.filter(
            content_type__app_label="accounts", content_type__model="user",
        ))

    def setUp(self):
        if getattr(getattr(self, self._testMethodName), "legacy", False):
            self.client.force_login(self.admin)
        else:
            force_session(self.client, self.admin)
        self.list_url = reverse("admin:accounts_user_changelist")
        self.add_url = reverse("admin:accounts_user_add")
        pk = self.employee.pk
        self.edit_url = reverse("admin:accounts_user_change", args=[pk])
        self.password_url = reverse("admin:auth_user_password_change", args=[pk])
        self.delete_url = reverse("admin:accounts_user_delete", args=[pk])
        self.profile = {
            "first_name": "DEMO-AZIZ-Prénom",
            "last_name": "DEMO-AZIZ-Nom",
            "email": "  DEMO-AZIZ-New@EXAMPLE.TEST  ",
        }
        self.creation = dict(
            self.profile, username="DEMO-AZIZ-new",
            roles_present="1", account_status="active",
            password1=self.secret, password2=self.secret,
        )
        self.grants = {
            "is_staff": "on", "is_superuser": "on", "is_active": "on",
            "groups": [self.group.pk], "user_permissions": [self.permissions[0].pk],
        }

    def test_admin_access_and_fields(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 200)
        for url, fields in (
            (self.add_url, {*self.creation, "business_roles"}),
            (self.edit_url, {*self.profile, "password", "business_roles",
                             "roles_present", "account_status"}),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.context["adminform"].form.fields), fields)
            self.assertContains(response, 'name="roles_present"')
            self.assertEqual(response.context["adminform"].form["account_status"].value(), "active")

    def test_access_denied_even_with_explicit_permissions(self):
        staff = User.objects.create_user(
            username="DEMO-AZIZ-staff", email="DEMO-AZIZ-staff@example.test",
            is_staff=True,
        )
        history = reverse("admin:accounts_user_history", args=[self.employee.pk])
        for user, status, grants in (
            (None, 302, []),
            (self.employee, 302, []),
            (staff, 403, []),
            (staff, 403, self.permissions),
        ):
            self.client.logout()
            if user:
                user.user_permissions.set(grants)
                force_session(self.client, user)
            for url in (self.list_url, self.add_url, self.edit_url, history,
                        self.password_url, self.delete_url):
                with self.subTest(url=url, status=status):
                    self.assertEqual(self.client.get(url).status_code, status)
            for url in (self.edit_url, self.add_url, self.password_url):
                self.assertEqual(self.client.post(url, self.creation).status_code, status)
        original = self.employee.password
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.password, original)
        self.assertEqual(self.employee.first_name, "")
        self.assertEqual(User.objects.count(), 3)
        self.assertEqual(self.client.get(reverse("admin:password_change")).status_code, 200)

    def test_employee_creation_ignores_privileges(self):
        response = self.client.post(self.add_url, {**self.creation, **self.grants})
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username=self.creation["username"])
        self.assertEqual(user.email, "demo-aziz-new@example.test")
        self.assertTrue(user.check_password(self.secret))
        self.assertNotEqual(user.password, self.secret)
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertFalse(user.groups.exists() or user.user_permissions.exists())

    def test_late_email_conflict_on_add_and_change(self):
        account_admin = admin.site._registry[User]
        save = account_admin.save_model

        def conflict(request, obj, form, change):
            # Insert after form validation. Rollback removes this synthetic
            # competitor too, so redisplay must never retry the write.
            User.objects.create_user("DEMO-AZIZ-competitor", obj.email)
            save(request, obj, form, change)

        change = dict(self.profile, roles_present="1", account_status="inactive")
        for url, data in ((self.add_url, self.creation), (self.edit_url, change)):
            with self.subTest(url=url), patch.object(account_admin, "save_model", side_effect=conflict) as write:
                response = self.client.post(url, data)
                write.assert_called_once()
                self.assertContains(response, "Cette adresse électronique est déjà utilisée.")
                self.assertTrue(response.context["adminform"].form.has_error("email", "unique"))
                self.assertContains(response, self.profile["first_name"])
                self.assertNotIn(self.secret.encode(), response.content)
                self.assertEqual(User.objects.count(), 2)
                self.employee.refresh_from_db()
                self.assertEqual(self.employee.email, "demo-aziz-old@example.test")
                self.assertTrue(self.employee.is_active)

    def test_unrelated_integrity_error_propagates(self):
        def duplicate_username(request, obj, form, change):
            User.objects.create_user(self.employee.username, obj.email)

        with patch.object(admin.site._registry[User], "save_model", side_effect=duplicate_username):
            with self.assertRaises(IntegrityError) as error:
                self.client.post(self.add_url, self.creation)
        self.assertNotEqual(error.exception.__cause__.diag.constraint_name, "accounts_user_email_uniq")
        self.assertEqual(User.objects.count(), 2)

    def test_invalid_email(self):
        for value in (None, "", "   ", "DEMO-AZIZ-invalid", "DEMO-AZIZ-OLD@example.test"):
            with self.subTest(value=value):
                data = self.creation.copy()
                if value is None:
                    del data["email"]
                else:
                    data["email"] = value
                response = self.client.post(self.add_url, data)
                self.assertIn("email", response.context["adminform"].form.errors)
        self.assertEqual(User.objects.count(), 2)

    def test_inactive_canonical_address_reserved(self):
        self.employee.is_active = False
        self.employee.email = "demo-aziz-new@example.test"
        self.employee.save()
        self.assert_inactive_address_reserved("demo-aziz-new@example.test")

    @legacy_admin
    def test_inactive_legacy_address_reserved(self):
        stored = "\tDEMO-AZIZ-new@Example.Test "
        User.objects.filter(pk=self.employee.pk).update(is_active=False, email=stored)
        self.assert_inactive_address_reserved(stored)

    def assert_inactive_address_reserved(self, stored):
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_active)
        self.assertEqual(self.employee.email, stored)
        response = self.client.post(self.add_url, self.creation)
        self.assertTrue(response.context["adminform"].form.has_error("email", "unique"))
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.email, stored)
        self.assertEqual(User.objects.count(), 2)

    def test_creation_requires_matching_strong_passwords(self):
        for first, second in ((self.secret, token_urlsafe(24)), ("123", "123"), ("", "")):
            data = dict(self.creation, password1=first, password2=second, usable_password="false")
            response = self.client.post(self.add_url, data)
            self.assertTrue(response.context["adminform"].form.errors)
        self.assertEqual(User.objects.count(), 2)

    def test_profile_preserves_identity_and_access(self):
        user = self.employee
        user.is_active = False
        user.set_password(self.secret)
        user.save()
        user.groups.add(self.group)
        user.user_permissions.add(self.permissions[0])
        profile = dict(self.profile, roles_present="1", account_status="inactive")
        data = dict(profile, **self.grants)
        data.update(username="DEMO-AZIZ-forged", password="DEMO-AZIZ-forged",
                    groups=[], user_permissions=[])
        self.assertEqual(self.client.post(self.edit_url, data).status_code, 302)
        saved = User.objects.get(pk=user.pk)
        for field in ("username", "password", "is_active", "is_staff", "is_superuser",
                      "date_joined", "last_login"):
            self.assertEqual(getattr(saved, field), getattr(user, field))
        self.assertEqual(list(saved.groups.all()), [self.group])
        self.assertEqual(list(saved.user_permissions.all()), [self.permissions[0]])
        self.assertEqual(saved.first_name, self.profile["first_name"])
        self.assertEqual(saved.last_name, self.profile["last_name"])
        self.assertEqual(saved.email, "demo-aziz-new@example.test")
        self.assertEqual(self.client.post(self.edit_url, profile).status_code, 302)

    def test_admin_login_and_self_edit(self):
        self.assert_admin_login_and_self_edit()

    @legacy_admin
    def test_legacy_admin_login_and_empty_email_correction(self):
        User.objects.filter(pk=self.admin.pk).update(email="")
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.email, "")
        self.assert_admin_login_and_self_edit()

    def assert_admin_login_and_self_edit(self):
        username = self.admin.username
        original_password = self.admin.password
        original_email = self.admin.email
        self.client.logout()
        response = self.client.post(reverse("admin:login"), {
            "username": self.admin.username, "password": self.secret,
        })
        self.assertEqual(response.status_code, 302)
        url = reverse("admin:accounts_user_change", args=[self.admin.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.email, original_email)
        for value in ("", self.employee.email.upper()):
            response = self.client.post(url, dict(self.profile, email=value))
            self.assertIn("email", response.context["adminform"].form.errors)
        data = dict(self.profile, is_active="", is_staff="", is_superuser="")
        attempt = self.client.post(url, dict(data, account_status="inactive"))
        self.assertContains(attempt, "accès de ce compte sont protégés")
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.email, original_email)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.username, username)
        self.assertEqual(self.admin.password, original_password)
        self.assertEqual(self.admin.email, "demo-aziz-new@example.test")
        self.assertTrue(self.admin.is_active and self.admin.is_staff and self.admin.is_superuser)
        self.assertEqual(self.client.get(self.list_url).status_code, 200)

    def test_deletion_disabled(self):
        self.assertEqual(self.client.post(self.delete_url, {"post": "yes"}).status_code, 403)
        response = self.client.post(self.list_url, {
            "action": "delete_selected", "_selected_action": self.employee.pk, "post": "yes",
        })
        self.assertNotContains(response, "delete_selected")
        self.assertTrue(User.objects.filter(pk=self.employee.pk).exists())

    def test_password_change(self):
        password = token_urlsafe(24)
        for first, second in ((password, token_urlsafe(24)), ("123", "123")):
            response = self.client.post(self.password_url, {
                "password1": first, "password2": second,
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["adminForm"].form.errors)
        response = self.client.post(self.password_url, {
            "password1": password, "password2": password,
        })
        self.assertEqual(response.status_code, 302)
        self.employee.refresh_from_db()
        self.assertTrue(self.employee.check_password(password))

    def test_cannot_disable_own_password(self):
        url = reverse("admin:auth_user_password_change", args=[self.admin.pk])
        response = self.client.post(url, {"usable_password": "false", "unset-password": "1"})
        self.assertEqual(response.status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(self.secret))

    def edit(self, *names, status="active"):
        data = dict(self.profile, roles_present="1", account_status=status,
                    business_roles=[self.roles[name].pk for name in names])
        self.assertEqual(self.client.post(self.edit_url, data).status_code, 302)
        self.employee.refresh_from_db()

    def test_create_with_roles(self):
        for index, names in enumerate(((PLANNER,), (PLANNER, DISPATCHER))):
            username = f"DEMO-AZIZ-create-{index}"
            data = dict(self.creation, username=username, email=f"{username}@example.test",
                        business_roles=[self.roles[name].pk for name in names],
                        account_status="inactive" if index else "active")
            self.assertEqual(self.client.post(self.add_url, data).status_code, 302)
            user = User.objects.get(username=username)
            self.assertEqual(user.is_active, not index)
            self.assertCountEqual(user.groups.values_list("name", flat=True), names)

    def test_role_and_status_transitions(self):
        user = self.employee
        user.groups.add(self.group)
        user.user_permissions.add(self.permissions[0])
        original = user.password
        self.edit(PLANNER, DISPATCHER)
        self.assertCountEqual(user.groups.all(), [self.group, self.roles[PLANNER], self.roles[DISPATCHER]])
        self.edit(PLANNER, status="inactive")
        self.assertFalse(user.is_active)
        self.assertCountEqual(user.groups.all(), [self.group, self.roles[PLANNER]])
        form = self.client.get(self.edit_url).context["adminform"].form
        self.assertEqual(form["account_status"].value(), "inactive")
        self.assertEqual(form.initial["business_roles"], [self.roles[PLANNER].pk])
        self.edit(PLANNER)
        self.assertTrue(user.is_active)
        self.assertCountEqual(user.groups.all(), [self.group, self.roles[PLANNER]])
        self.edit()
        self.assertEqual(list(user.groups.all()), [self.group])
        self.assertEqual(list(user.user_permissions.all()), [self.permissions[0]])
        self.assertEqual(user.password, original)

    def test_invalid_or_incomplete_access(self):
        self.employee.groups.add(self.roles[PLANNER])
        valid = dict(self.profile, roles_present="1", account_status="inactive")
        for data in (
            dict(valid, business_roles=[self.group.pk]),
            dict(valid, business_roles=[999999]),
            dict(valid, business_roles=["invalid"]),
            dict(valid, account_status="unknown"),
            dict(self.profile, roles_present="1"),
            dict(self.profile, account_status="inactive"),
        ):
            response = self.client.post(self.edit_url, data)
            self.assertTrue(response.context["adminform"].form.errors)
            self.employee.refresh_from_db()
            self.assertTrue(self.employee.is_active)
            self.assertEqual(list(self.employee.groups.all()), [self.roles[PLANNER]])

    def test_missing_role_configuration(self):
        missing = self.roles[DATA_ENTRY].pk
        self.roles[DATA_ENTRY].delete()
        self.employee.groups.add(self.group)
        response = self.client.get(self.edit_url)
        self.assertContains(response, "certains rôles métier ne sont pas initialisés")
        self.assertContains(response, "Planificateur")
        self.assertNotContains(response, "Agent de saisie")
        response = self.client.post(self.edit_url, dict(
            self.creation, business_roles=[missing],
        ))
        self.assertIn("business_roles", response.context["adminform"].form.errors)
        self.edit(PLANNER)
        self.assertTrue(self.employee.groups.filter(pk=self.group.pk).exists())
        self.assertFalse(Group.objects.filter(name=DATA_ENTRY).exists())

    def test_stale_employee_form_after_promotion(self):
        self.employee.groups.add(self.roles[PLANNER])
        self.assertContains(self.client.get(self.edit_url), 'name="business_roles"')
        for staff, superuser in ((True, False), (False, True), (True, True)):
            User.objects.filter(pk=self.employee.pk).update(is_staff=staff, is_superuser=superuser)
            response = self.client.get(self.edit_url)
            self.assertNotContains(response, 'name="business_roles"')
            self.assertNotContains(response, 'name="account_status"')
            self.assertContains(response, "Planificateur")
            for change in ({"account_status": "inactive"},
                           {"roles_present": "1", "business_roles": [self.roles[DISPATCHER].pk]}):
                response = self.client.post(self.edit_url, {**self.profile, **change})
                self.assertContains(response, "accès de ce compte sont protégés")
            self.assertEqual(self.client.post(self.edit_url, self.profile).status_code, 302)
            self.employee.refresh_from_db()
            self.assertTrue(self.employee.is_active)
            self.assertEqual((self.employee.is_staff, self.employee.is_superuser), (staff, superuser))
            self.assertEqual(list(self.employee.groups.all()), [self.roles[PLANNER]])

    def test_group_admin_removed(self):
        self.assertFalse(admin.site.is_registered(Group))
        group = self.roles[PLANNER]
        for action in ("changelist", "add", "change", "delete", "history"):
            args = [] if action in ("changelist", "add") else [group.pk]
            with self.assertRaises(NoReverseMatch):
                reverse(f"admin:auth_group_{action}", args=args)
        self.employee.is_staff = True
        self.employee.save()
        self.employee.user_permissions.set(Permission.objects.filter(
            content_type__app_label="auth", content_type__model="group",
        ))
        force_session(self.client, self.employee)
        response = self.client.post(f"/admin/auth/group/{group.pk}/change/", {
            "name": "DEMO-AZIZ-forged", "permissions": [self.permissions[0].pk],
        })
        self.assertEqual(response.status_code, 404)
        group.refresh_from_db()
        self.assertEqual(group.name, PLANNER)
        self.assertFalse(group.permissions.exists())

    def test_list_roles_and_filters(self):
        self.employee.groups.add(self.group, self.roles[PLANNER], self.roles[DISPATCHER])
        response = self.client.get(self.list_url)
        self.assertContains(response, "Planificateur, Dispatcher")
        self.assertContains(response, "Aucun rôle métier")
        self.assertNotContains(response, self.group.name)
        for params in ({"role": PLANNER}, {"role": DISPATCHER}, {"q": self.employee.email}):
            result = self.client.get(self.list_url, params).context["cl"]
            self.assertEqual(list(result.result_list), [self.employee])
        self.employee.is_active = False
        self.employee.save()
        result = self.client.get(self.list_url, {"is_active__exact": "0"}).context["cl"]
        self.assertEqual(list(result.result_list), [self.employee])

    def test_list_query_count(self):
        def measure(size):
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(self.list_url, {"is_staff__exact": "0"})
                self.assertEqual(response.context["cl"].result_count, size)
                self.assertContains(response, "Planificateur")
            return len(queries)

        self.employee.groups.add(self.roles[PLANNER])
        single = measure(1)
        for i in range(9):
            name = f"DEMO-AZIZ-list-{i}"
            user = User.objects.create_user(username=name, email=f"{name}@example.test")
            user.groups.add(self.roles[PLANNER])
        multiple = measure(10)
        print(f"Account list queries: 1 = {single}, 10 = {multiple}")
        self.assertEqual(single, multiple)

    def test_live_session_permissions_and_reactivation(self):
        client = Client()
        self.employee.set_password(self.secret)
        self.employee.save()
        self.employee.groups.add(self.roles[PLANNER])
        credentials = {"username": self.employee.username, "password": self.secret}
        def sign_in():
            response = client.post("/api/v1/auth/login/", {
                "email": self.employee.email, "password": self.secret,
            }, content_type="application/json")
            self.assertEqual(response.status_code, 200)
        sign_in()
        operations = "/api/v1/operations/"
        me = "/api/v1/me/"
        self.assertEqual(self.client.get(me).json()["roles"], [])
        self.assertEqual(self.client.get(operations).status_code, 200)
        self.assertEqual(client.get(operations).status_code, 200)
        self.edit(DATA_ENTRY)
        self.assertEqual(client.get(operations).status_code, 403)
        self.assertEqual(client.get(me).json()["roles"], [DATA_ENTRY])
        self.edit()
        self.assertEqual(client.get(me).json(), {
            "id": self.employee.pk, "username": self.employee.username,
            "full_name": self.employee.get_full_name(), "is_superuser": False, "roles": [],
        })
        self.assertEqual(client.get(operations).status_code, 403)
        self.employee.groups.add(self.group)
        self.assertEqual(client.get(me).json()["roles"], [self.group.name])
        self.assertEqual(client.get(operations).status_code, 403)
        self.edit(PLANNER)
        self.assertEqual(client.get(operations).status_code, 200)
        self.edit(PLANNER, status="inactive")
        self.assertEqual(client.get(operations).status_code, 403)
        self.assertEqual(client.get(me).status_code, 403)
        self.assertFalse(Client().login(**credentials))
        self.edit(PLANNER)
        self.assertEqual(client.get(operations).status_code, 403)
        sign_in()
        self.assertEqual(client.get(operations).status_code, 200)
        self.assertTrue(Client().login(**credentials))
