from datetime import timedelta
from secrets import token_urlsafe
from unittest.mock import patch

from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.db import DatabaseError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AccountSessionState, User
from .session_http import GENERATION
from .session_services import change_account_password

AUTH = "/api/v1/auth/"
ME = "/api/v1/me/"


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "DEMO-AZIZ-http"}},
)
class AuthHttpTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = " " + token_urlsafe(24) + " "
        cls.agent = User.objects.create_user("DEMO-AZIZ-agent", "DEMO-AZIZ-agent@example.test", cls.password)
        cls.admin = User.objects.create_superuser("DEMO-AZIZ-admin", "DEMO-AZIZ-admin@example.test", cls.password)

    def setUp(self):
        cache.clear()
        self.client = Client(enforce_csrf_checks=True)
        self.token = self.csrf(self.client)

    def csrf(self, client):
        response = client.get(AUTH + "csrf/")
        self.assertIn("no-store", response["Cache-Control"])
        return response.json()["csrfToken"]

    def post(self, path, body=None, token=None):
        return self.client.post(AUTH + path + "/", body or {}, content_type="application/json",
                                HTTP_X_CSRFTOKEN=token or self.token)

    def login(self, user=None):
        user = user or self.agent
        response = self.post("login", {"email": " " + user.email.upper(), "password": self.password})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["authenticated"])
        self.token = response.json()["csrfToken"]
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(response.cookies["sessionid"]["httponly"])
        return AccountSessionState.objects.get(user=user)

    def test_anonymous_csrf_and_logout(self):
        self.assertNotIn("sessionid", self.client.cookies)
        self.assertEqual(self.client.get(ME).json()["code"], "authentication_required")
        for name in ("login", "logout", "activity"):
            self.assertEqual(self.client.post(AUTH + name + "/").json()["code"], "csrf_failed")
        self.assertEqual(self.post("activity").status_code, 403)
        self.assertEqual(self.post("logout").status_code, 204)
        self.assertEqual(self.client.get(AUTH + "logout/").status_code, 405)
        self.assertEqual(self.client.get("/api-auth/login/").status_code, 404)

    def test_rotation_permissions_activity_logout(self):
        old = self.token
        state = self.login()
        self.assertEqual(self.post("logout", token=old).json()["code"], "csrf_failed")
        self.assertEqual(self.post("logout", {"user": 1}).status_code, 400)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.assertEqual(self.client.get("/api/v1/operations/").json()["code"], "permission_denied")
        self.assertEqual(self.client.get(ME).json()["roles"], [])
        self.csrf(self.client)
        initial = state.last_activity_at
        state.refresh_from_db()
        self.assertEqual(state.last_activity_at, initial)
        self.assertEqual(self.post("activity").status_code, 204)
        state.refresh_from_db()
        self.assertGreater(state.last_activity_at, initial)
        self.assertEqual(self.post("logout").status_code, 204)
        self.assertFalse(AccountSessionState.objects.exists())
        self.assertEqual(self.post("logout").status_code, 204)
        self.assertEqual(self.client.get(ME).status_code, 403)

    def test_strict_input_and_uniform_errors(self):
        self.login(self.admin)
        for data in ({}, {"username": self.agent.username, "password": self.password},
                     {"email": [], "password": False}, {"password": "", "email": self.agent.email}):
            self.assertEqual(self.post("login", data).json()["code"], "validation_error")
        wrong = self.post("login", {"email": self.agent.email, "password": self.password.strip()})
        self.assertEqual(wrong.status_code, 400)
        User.objects.filter(pk=self.agent.pk).update(is_active=False)
        for email in (self.agent.email, "DEMO-AZIZ-missing@example.test"):
            self.assertEqual(self.post("login", {"email": email, "password": self.password}).json(), wrong.json())
        self.assertEqual(self.client.get(ME).json()["id"], self.admin.pk)

    def test_relogin_and_switch(self):
        first = self.login()
        session = self.client.session
        session["private"] = "DEMO-AZIZ"
        session.save()
        self.assertNotEqual(first.generation, self.login().generation)
        self.assertNotEqual(session.session_key, self.client.session.session_key)
        self.login(self.admin)
        self.assertNotIn("private", self.client.session)
        self.assertFalse(AccountSessionState.objects.filter(user=self.agent).exists())
        self.assertEqual(self.client.get("/admin/").status_code, 200)

    def test_admin_replacement_in_both_directions(self):
        self.login(self.admin)
        admin = Client(enforce_csrf_checks=True)
        response = admin.post("/admin/login/", {"username": self.admin.username, "password": self.password},
                              HTTP_X_CSRFTOKEN=self.csrf(admin))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(ME).json()["code"], "session_replaced")
        self.assertEqual(self.post("logout").status_code, 204)
        self.assertEqual(admin.get(ME).status_code, 200)
        self.login(self.admin)
        self.assertEqual(admin.get("/admin/").status_code, 302)
        self.assertEqual(admin.get(ME).json()["code"], "session_replaced")
        self.client.post("/admin/logout/", HTTP_X_CSRFTOKEN=self.token)
        self.assertFalse(AccountSessionState.objects.exists())
        self.assertEqual(self.client.get(ME).status_code, 403)

    def test_expiration_and_missing_generation(self):
        for hours, minutes, code in ((1, 30, "session_inactive"), (8, 0, "session_expired")):
            self.login()
            now = timezone.now()
            AccountSessionState.objects.update(authenticated_at=now - timedelta(hours=hours),
                                               last_activity_at=now - timedelta(minutes=minutes))
            self.assertEqual(self.client.get(ME).json()["code"], code)
            self.assertEqual(self.post("activity").json()["code"], code)
        self.login()
        session = self.client.session
        del session[GENERATION]
        session.save()
        self.assertEqual(self.client.get(ME).json()["code"], "session_invalid")

    def test_failed_persistence_rolls_back(self):
        state = self.login()
        save = SessionStore.save

        def failing_save(store, *args, **kwargs):
            if store.get(GENERATION) not in (None, str(state.generation)):
                raise DatabaseError("DEMO-AZIZ")
            return save(store, *args, **kwargs)

        with patch.object(SessionStore, "save", failing_save):
            response = self.post("login", {"email": self.agent.email, "password": self.password})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("sessionid", response.cookies)
        self.assertEqual(self.client.get(ME).status_code, 200)

    def test_limits_do_not_renew_or_replace(self):
        state = self.login()
        for _ in range(5):
            self.assertEqual(self.post("login", {"email": self.agent.email, "password": "bad"}).status_code, 400)
        blocked = self.post("login", {"email": self.agent.email, "password": self.password})
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked["Retry-After"]), 0)
        for _ in range(12):
            self.assertEqual(self.post("activity").status_code, 204)
        state.refresh_from_db()
        self.assertEqual(self.post("activity").status_code, 429)
        self.assertEqual(AccountSessionState.objects.get().last_activity_at, state.last_activity_at)

    def test_internal_password_reset(self):
        self.login()
        new = token_urlsafe(24)
        change_account_password(user_id=self.agent.pk, password=new)
        self.assertFalse(AccountSessionState.objects.exists())
        self.agent.refresh_from_db()
        self.assertTrue(self.agent.check_password(new))
        self.assertEqual(self.client.get(ME).status_code, 403)

    def test_password_changes(self):
        self.login()
        admin = Client()
        admin.post("/admin/login/", {"username": self.admin.username, "password": self.password})
        url = reverse("admin:auth_user_password_change", args=[self.agent.pk])
        new = token_urlsafe(24)
        admin.post(url, {"password1": new, "password2": "bad"})
        self.assertEqual(self.client.get(ME).status_code, 200)
        self.assertEqual(admin.post(url, {"password1": new, "password2": new}).status_code, 302)
        self.assertFalse(AccountSessionState.objects.filter(user=self.agent).exists())
        self.assertEqual(self.client.get(ME).status_code, 403)
        self.assertEqual(admin.get(ME).status_code, 200)
        response = admin.post(reverse("admin:password_change"), {
            "old_password": self.password, "new_password1": new, "new_password2": new,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(admin.get(ME).status_code, 403)
        self.assertFalse(AccountSessionState.objects.exists())
