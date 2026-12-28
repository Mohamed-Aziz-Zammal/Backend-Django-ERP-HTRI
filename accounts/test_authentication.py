from concurrent.futures import ThreadPoolExecutor
from secrets import token_urlsafe
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from django.contrib.auth.models import Group, Permission
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from core.roles import DISPATCHER, PLANNER

from .authentication import authenticate_application_user, validate_application_credentials
from .backends import ApplicationEmailBackend
from .models import User
from .test_migrations import verify_test_database


EMAIL = "demo-aziz-auth@example.test"
USERNAME = "DEMO-AZIZ-auth"
MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"
EMAIL_BACKEND = "accounts.backends.ApplicationEmailBackend"
FAST = "django.contrib.auth.hashers.MD5PasswordHasher"
UPGRADE_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher", FAST]


@override_settings(PASSWORD_HASHERS=[FAST])
class ApplicationAuthenticationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.secret = token_urlsafe(24)
        cls.user = User.objects.create_user(USERNAME, EMAIL, cls.secret)

    def setUp(self):
        self.request = RequestFactory().post("/")
        self.events = []

        def record(sender, signal, request, **kwargs):
            self.events.append((signal, request))

        for signal in (user_logged_in, user_login_failed):
            signal.connect(record, weak=False)
            self.addCleanup(signal.disconnect, record)

    def verify(self, email=EMAIL):
        return authenticate_application_user(self.request, email=email, password=self.secret)

    def test_success_without_session_or_writes(self):
        with self.assertNumQueries(1):
            result = self.verify()
        self.assertEqual(result, self.user)
        self.assertEqual(result.backend, EMAIL_BACKEND)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.last_login)
        self.assertFalse(Session.objects.exists())
        self.assertFalse(hasattr(self.request, "session"))
        self.assertEqual(self.events, [])

    def test_canonical_email_and_single_dispatch(self):
        with patch("accounts.authentication.authenticate", wraps=authenticate) as dispatch:
            self.assertEqual(self.verify("\u00a0" + EMAIL.upper() + "\t"), self.user)
        dispatch.assert_called_once_with(self.request, application_email=EMAIL, password=self.secret)
        self.assertEqual(
            authenticate(application_email=EMAIL.upper(), password=self.secret), self.user,
        )

    def test_username_and_unexpected_identifiers_rejected(self):
        with self.assertRaises(ValidationError):
            self.verify(USERNAME)
        for extra in ({"username": USERNAME}, {"identifier": EMAIL}, {"application_email": EMAIL}):
            with self.assertRaises(TypeError):
                authenticate_application_user(self.request, email=EMAIL, password=self.secret, **extra)
        self.assertEqual(self.events, [])

    def test_username_email_collision(self):
        other_secret = token_urlsafe(24)
        other = User.objects.create_user(EMAIL, "DEMO-AZIZ-other@example.test", other_secret)
        self.assertEqual(self.verify(), self.user)
        self.assertIsNone(authenticate_application_user(None, email=EMAIL, password=other_secret))
        self.assertEqual(authenticate(username=EMAIL, password=other_secret), other)

    def test_unknown_email_dummy_work_and_no_creation(self):
        with patch("accounts.backends.make_password", wraps=make_password) as hashing:
            self.assertIsNone(self.verify("DEMO-AZIZ-missing@example.test"))
        hashing.assert_called_once_with(self.secret)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(self.events, [(user_login_failed, self.request)])

    def test_incorrect_password(self):
        self.assertIsNone(authenticate_application_user(
            self.request, email=EMAIL, password=token_urlsafe(24),
        ))
        self.assertEqual(self.events, [(user_login_failed, self.request)])

    def test_invalid_email_inputs(self):
        values = (
            None, "", " \t", 123, [], {}, USERNAME, EMAIL + "\0",
            "DEMO-AZIZ-" + "x" * 245 + "@example.test",
            "DEMO-AZIZ-" + "\u0130" * 120 + "@example.test",
        )
        with self.assertNumQueries(0):
            for email in values:
                with self.subTest(email=email), self.assertRaises(ValidationError) as raised:
                    self.verify(email)
                self.assertEqual(set(raised.exception.error_dict), {"email"})
            with self.assertRaises(ValidationError) as missing:
                authenticate_application_user(self.request)
            self.assertEqual(set(missing.exception.error_dict), {"email", "password"})
        self.assertEqual(self.events, [])

    def test_missing_and_invalid_passwords(self):
        for value in (None, "", 0, False, [], {}, b"bytes"):
            with self.assertRaises(ValidationError) as raised:
                authenticate_application_user(self.request, email=EMAIL, password=value)
            self.assertEqual(set(raised.exception.error_dict), {"password"})
        with self.assertRaises(ValidationError):
            authenticate_application_user(self.request, email=EMAIL)
        self.assertEqual(self.events, [])

    def test_direct_backend_invalid_credentials(self):
        backend = ApplicationEmailBackend()
        for email, password in ((USERNAME, self.secret), (EMAIL, None), (EMAIL, 1)):
            self.assertIsNone(backend.authenticate(None, application_email=email, password=password))

    def test_inactive_user(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertIsNone(self.verify())
        self.assertEqual(self.events, [(user_login_failed, self.request)])

    def test_no_role_required(self):
        result = self.verify()
        self.assertFalse(result.groups.exists())
        self.assertFalse(result.is_staff)
        self.assertFalse(result.is_superuser)

    def test_superuser_without_groups_and_admin_login(self):
        admin = User.objects.create_superuser(
            "DEMO-AZIZ-admin", "DEMO-AZIZ-admin@example.test", self.secret,
        )
        result = self.verify(admin.email)
        self.assertEqual(result, admin)
        self.assertTrue(result.is_superuser and result.is_staff)
        self.assertFalse(result.groups.exists())
        self.assertTrue(result.has_perm("accounts.change_user"))
        response = self.client.post(reverse("admin:login"), {
            "username": admin.username, "password": self.secret,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(reverse("current-user")).json()["id"], admin.pk)

    def test_password_preserved_without_strength_validation(self):
        raw = " " + token_urlsafe(3) + "\t"
        self.user.set_password(raw)
        self.user.save(update_fields=["password"])
        self.assertIs(validate_application_credentials(EMAIL, raw)[1], raw)
        self.assertEqual(authenticate_application_user(None, email=EMAIL, password=raw), self.user)
        self.assertIsNone(authenticate_application_user(None, email=EMAIL, password=raw.strip()))

    @override_settings(PASSWORD_HASHERS=UPGRADE_HASHERS)
    def test_technical_upgrade_changes_only_password_hash(self):
        before = User.objects.values().get(pk=self.user.pk)
        self.assertEqual(identify_hasher(self.user.password).algorithm, "md5")
        result = self.verify()
        after = User.objects.values().get(pk=self.user.pk)
        upgraded = after.pop("password")
        before.pop("password")
        self.assertEqual(before, after)
        self.assertEqual(identify_hasher(upgraded).algorithm, "pbkdf2_sha256")
        self.assertTrue(check_password(self.secret, upgraded))
        self.assertTrue(result.password == upgraded)
        self.assertEqual(self.events, [])
        self.assertFalse(Session.objects.exists())

    def test_unusable_password(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.assertIsNone(self.verify())
        self.assertEqual(self.events, [(user_login_failed, self.request)])

    def test_django_username_routing(self):
        self.assertEqual(settings.AUTHENTICATION_BACKENDS, [MODEL_BACKEND, EMAIL_BACKEND])
        with patch("accounts.backends.validate_application_credentials") as validate:
            result = authenticate(username=USERNAME, password=self.secret)
            self.assertEqual(result.backend, MODEL_BACKEND)
            self.assertIsNone(authenticate(username=USERNAME, password=token_urlsafe(24)))
        validate.assert_not_called()

    def test_get_user_eligibility(self):
        backend = ApplicationEmailBackend()
        with self.assertNumQueries(1):
            self.assertEqual(backend.get_user(self.user.pk), self.user)
        self.assertEqual(backend.get_user(str(self.user.pk)), self.user)
        self.assertIsNone(backend.get_user(self.user.pk + 1))
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertIsNone(backend.get_user(self.user.pk))
        self.assertEqual(self.events, [])

    def test_multiple_roles_and_group_permissions_preserved(self):
        planner = Group.objects.create(name=PLANNER)
        dispatcher = Group.objects.create(name=DISPATCHER)
        planner.permissions.add(Permission.objects.get(
            content_type__app_label="accounts", codename="view_user",
        ))
        self.user.groups.add(planner, dispatcher)
        result = self.verify()
        self.assertTrue(result.has_perm("accounts.view_user"))
        self.assertFalse(result.has_perm("accounts.change_user"))
        self.assertSetEqual(set(result.groups.all()), {planner, dispatcher})
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_staff or self.user.is_superuser)
        self.assertTrue(self.user.is_active)


@override_settings(PASSWORD_HASHERS=UPGRADE_HASHERS)
class PasswordUpgradeConcurrencyTests(TransactionTestCase):
    def test_intervening_password_change_prevents_stale_upgrade(self):
        main_pid = verify_test_database()
        original, replacement = token_urlsafe(24), token_urlsafe(24)
        user = User.objects.create(
            username=USERNAME, email=EMAIL, password=make_password(original, hasher="md5"),
        )

        def change_password():
            try:
                pid = verify_test_database()
                account = User.objects.get(pk=user.pk)
                account.set_password(replacement)
                account.save(update_fields=["password"])
                return pid
            finally:
                connection.close()

        def prepare_upgrade(raw):
            # Commit on a separate connection after verification, before persistence.
            upgraded = make_password(raw)
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertNotEqual(pool.submit(change_password).result(timeout=15), main_pid)
            return upgraded

        with patch("accounts.backends.make_password", side_effect=prepare_upgrade):
            self.assertIsNone(authenticate_application_user(None, email=EMAIL, password=original))
        user.refresh_from_db()
        self.assertTrue(check_password(replacement, user.password))
        self.assertFalse(check_password(original, user.password))
        self.assertIsNone(user.last_login)
