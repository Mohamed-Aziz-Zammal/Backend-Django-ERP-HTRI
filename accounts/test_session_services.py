from dataclasses import FrozenInstanceError, fields
from secrets import token_urlsafe
from unittest.mock import patch
from uuid import UUID, uuid4

from django.contrib.auth import authenticate
from django.contrib.auth.hashers import identify_hasher
from django.contrib.auth.models import Group, Permission
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings

from core.roles import PLANNER

from . import session_services as services
from .models import AccountSessionState, User
from .session_services import SessionStatus
from .test_migrations import verify_test_database


FAST = "django.contrib.auth.hashers.MD5PasswordHasher"
UPGRADE = ["django.contrib.auth.hashers.PBKDF2PasswordHasher", FAST]
EMAIL = "demo-aziz-authority@example.test"


@override_settings(PASSWORD_HASHERS=[FAST])
class SessionServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        verify_test_database()
        cls.secret = " " + token_urlsafe(24) + " "
        cls.user = User.objects.create_user("DEMO-AZIZ-authority", EMAIL, cls.secret)
        cls.other = User.objects.create_superuser(
            "DEMO-AZIZ-other", "demo-aziz-other@example.test", cls.secret,
        )

    def setUp(self):
        self.request = RequestFactory().post("/")
        self.events = []

        def record(sender, signal, **kwargs):
            self.events.append(signal)

        for signal in (user_login_failed, user_logged_in):
            signal.connect(record, weak=False)
            self.addCleanup(signal.disconnect, record)

    def establish(self, email=EMAIL, **kwargs):
        return services.establish_session_authority(
            self.request, email=email, password=self.secret, **kwargs,
        )

    def state(self):
        return AccountSessionState.objects.values().get(pk=self.user.pk)

    def test_first_login_and_read_only_validation(self):
        self.assertFalse(self.user.groups.exists())
        with patch("accounts.authentication.authenticate", wraps=authenticate) as dispatch:
            authority = self.establish("  " + EMAIL.upper(), expected_user_id=self.user.pk)
        self.assertEqual(dispatch.call_count, 1)
        self.assertEqual(authority.user_id, self.user.pk)
        self.assertEqual(authority.backend, "accounts.backends.ApplicationEmailBackend")
        self.assertEqual(authority.generation.version, 4)
        self.assertEqual(authority.last_activity_at, authority.authenticated_at)
        self.assertIsNotNone(authority.authenticated_at.utcoffset())
        self.assertEqual({f.name for f in fields(authority)}, {
            "user_id", "backend", "generation", "authenticated_at", "last_activity_at",
        })
        self.assertFalse(str(authority.generation) in repr(authority))
        with self.assertRaises(FrozenInstanceError):
            authority.user_id = self.other.pk
        before = self.state()
        self.assertTrue(before["generation"] == authority.generation)
        self.assertEqual(before["authenticated_at"], authority.authenticated_at)
        self.assertEqual(before["last_activity_at"], authority.last_activity_at)
        for value in (authority.generation, str(authority.generation)):
            with self.assertNumQueries(1):
                result = services.validate_session_authority(user_id=self.user.pk, generation=value)
            self.assertTrue(result.is_valid)
            with self.assertRaises(FrozenInstanceError):
                result.status = SessionStatus.STATE_MISSING
        self.assertTrue(self.state() == before)
        self.assertEqual(self.events, [])
        self.assertFalse(hasattr(self.request, "session"))
        self.assertFalse(Session.objects.exists())
        self.user.refresh_from_db()
        self.assertIsNone(self.user.last_login)

    def test_replacement_stale_logout_and_repeated_logout(self):
        old = self.establish()
        new = self.establish()
        self.assertTrue(old.generation != new.generation)
        self.assertEqual(new.generation.version, 4)
        self.assertEqual(AccountSessionState.objects.count(), 1)
        stale = dict(user_id=self.user.pk, generation=old.generation)
        current = dict(user_id=self.user.pk, generation=str(new.generation))
        self.assertEqual(services.validate_session_authority(**stale).status, SessionStatus.GENERATION_MISMATCH)
        self.assertFalse(services.revoke_session_if_current(**stale))
        self.assertTrue(services.validate_session_authority(**current).is_valid)
        self.assertTrue(services.revoke_session_if_current(**current))
        self.assertFalse(services.revoke_session_if_current(**current))
        for service in (services.validate_session_authority, services.record_session_activity):
            self.assertEqual(service(**current).status, SessionStatus.STATE_MISSING)
        self.assertFalse(AccountSessionState.objects.exists())
        self.assertFalse(Session.objects.exists())

    def test_roles_permissions_and_unrelated_superuser_preserved(self):
        self.assertFalse(self.other.groups.exists())
        self.establish(self.other.email)
        unrelated = AccountSessionState.objects.values().get(pk=self.other.pk)
        group, _ = Group.objects.get_or_create(name=PLANNER)
        self.user.groups.add(group)
        permission = Permission.objects.get(content_type__app_label="accounts", codename="change_user")
        self.user.user_permissions.add(permission)
        before = list(User.objects.order_by("pk").values())
        for revoke in (False, True):
            authority = self.establish()
            metadata = dict(user_id=self.user.pk, generation=authority.generation)
            self.assertTrue(services.record_session_activity(**metadata).is_valid)
            if revoke:
                self.assertTrue(services.revoke_all_user_sessions(user_id=self.user.pk))
                self.assertFalse(services.revoke_all_user_sessions(user_id=self.user.pk))
            else:
                self.assertTrue(services.revoke_session_if_current(**metadata))
        self.assertTrue(AccountSessionState.objects.values().get() == unrelated)
        self.assertTrue(list(User.objects.order_by("pk").values()) == before)
        self.assertEqual(self.user.groups.get(), group)
        self.assertEqual(self.user.user_permissions.get(), permission)
        self.assertFalse(Session.objects.exists())
        self.assertEqual(self.events, [])

    def test_invalid_metadata_rejected_without_queries(self):
        authority = self.establish()
        before = self.state()
        invalid_ids = (None, True, False, 0, -1, 2**63, str(self.user.pk), 1.0, object())
        invalid_generations = (
            None, "", "invalid", True, object(), UUID(int=0), UUID(int=0, version=1),
            authority.generation.hex, "{" + str(authority.generation) + "}",
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".upper(),
        )
        cases = [(value, authority.generation) for value in invalid_ids]
        cases.extend((self.user.pk, value) for value in invalid_generations)
        with self.assertNumQueries(0):
            for index, (pk, generation) in enumerate(cases):
                with self.subTest(index=index):
                    expected = SessionStatus.UNAUTHENTICATED if pk is None else SessionStatus.INVALID_METADATA
                    for service in (services.validate_session_authority, services.record_session_activity):
                        result = service(user_id=pk, generation=generation)
                        self.assertEqual(result.status, expected)
                        self.assertFalse(result.is_valid)
                        self.assertIsNone(result.effective_deadline)
                    self.assertFalse(services.revoke_session_if_current(user_id=pk, generation=generation))
            for pk in invalid_ids:
                with self.assertRaises(ValueError):
                    services.revoke_all_user_sessions(user_id=pk)
                if pk is not None:
                    self.assertIsNone(self.establish(expected_user_id=pk))
        self.assertTrue(self.state() == before)

    def test_rejections_preserve_authority_and_dispatch_once(self):
        self.establish()
        before = self.state()
        for email, password in ((EMAIL, self.secret.strip()), ("demo-aziz-unknown@example.test", self.secret)):
            self.events.clear()
            with patch("accounts.authentication.authenticate", wraps=authenticate) as dispatch:
                result = services.establish_session_authority(self.request, email=email, password=password)
            self.assertIsNone(result)
            self.assertEqual(dispatch.call_count, 1)
            self.assertEqual(self.events, [user_login_failed])
        self.events.clear()
        with self.assertRaises(ValidationError):
            self.establish(self.user.username)
        with self.assertRaises(ValidationError):
            services.establish_session_authority(None, expected_user_id=self.user.pk)
        self.assertIsNone(self.establish(expected_user_id=self.other.pk))
        self.assertTrue(self.state() == before)
        self.assertEqual(self.events, [])

    def test_changed_email_cannot_redirect_known_identity(self):
        self.establish()
        before = self.state()
        User.objects.filter(pk=self.user.pk).update(email="demo-aziz-changed@example.test")
        self.assertIsNone(self.establish(expected_user_id=self.user.pk))
        User.objects.filter(pk=self.other.pk).update(email=EMAIL)
        self.assertIsNone(self.establish(expected_user_id=self.user.pk))
        self.assertTrue(self.state() == before)
        self.assertEqual(AccountSessionState.objects.count(), 1)

    def test_changed_password_requires_fresh_proof(self):
        self.establish()
        before = self.state()
        self.user.set_password(token_urlsafe(24))
        self.user.save(update_fields=["password"])
        self.assertIsNone(self.establish(expected_user_id=self.user.pk))
        self.assertTrue(self.state() == before)
        self.assertTrue(User.objects.get(pk=self.user.pk).password == self.user.password)

    def test_deleted_account_and_missing_expected_identity(self):
        pk = self.user.pk
        self.user.delete()
        self.assertIsNone(self.establish(expected_user_id=pk))
        self.assertIsNone(self.establish(self.other.email, expected_user_id=pk))
        metadata = dict(user_id=pk, generation=uuid4())
        for service in (services.validate_session_authority, services.record_session_activity):
            self.assertEqual(service(**metadata).status, SessionStatus.INVALID_METADATA)
        self.assertFalse(services.revoke_all_user_sessions(user_id=pk))
        self.assertFalse(AccountSessionState.objects.exists())

    def test_trigger_invalidation_ignores_cached_relation_and_requires_fresh_proof(self):
        old = self.establish()
        metadata = dict(user_id=self.user.pk, generation=old.generation)
        cached = self.user.session_state
        users = User.objects.filter(pk=self.user.pk)
        users.update(is_active=False)
        self.assertIsNone(self.establish())
        self.assertEqual(self.events, [user_login_failed])
        for service in (services.validate_session_authority, services.record_session_activity):
            self.assertEqual(service(**metadata).status, SessionStatus.ACCOUNT_INACTIVE)
        users.update(is_active=True)
        self.assertIs(self.user.session_state, cached)
        self.assertEqual(services.validate_session_authority(**metadata).status, SessionStatus.STATE_MISSING)
        self.assertIsNone(services.establish_session_authority(None, email=EMAIL, password=token_urlsafe(24)))
        self.assertFalse(AccountSessionState.objects.exists())
        self.assertTrue(self.establish().generation != old.generation)

    @override_settings(PASSWORD_HASHERS=UPGRADE)
    def test_technical_upgrade_and_failed_binding_rollback(self):
        before = User.objects.values().get(pk=self.user.pk)
        self.assertEqual(identify_hasher(before["password"]).algorithm, "md5")
        # Simulate an account visible to the backend only after the lock lookup missed.
        with patch.object(services, "_lock_user", return_value=None):
            self.assertIsNone(self.establish())
        self.assertTrue(User.objects.values().get(pk=self.user.pk) == before)
        self.assertFalse(AccountSessionState.objects.exists())
        self.assertIsNotNone(self.establish())
        after = User.objects.values().get(pk=self.user.pk)
        self.assertEqual(identify_hasher(after.pop("password")).algorithm, "pbkdf2_sha256")
        before.pop("password")
        self.assertTrue(after == before)
        self.assertEqual(self.events, [])

    def test_failed_replacement_rolls_back_rehash_and_preserves_state(self):
        self.establish()
        before = self.state()
        with self.settings(PASSWORD_HASHERS=UPGRADE):
            with patch.object(services, "_database_now", side_effect=OperationalError):
                with self.assertRaises(OperationalError):
                    self.establish()
        self.assertTrue(self.state() == before)
        self.assertTrue(User.objects.get(pk=self.user.pk).password == self.user.password)


@override_settings(PASSWORD_HASHERS=[FAST])
class SessionTransactionTests(TransactionTestCase):
    def setUp(self):
        verify_test_database()
        self.secret = token_urlsafe(24)
        self.user = User.objects.create_user("DEMO-AZIZ-transaction", EMAIL, self.secret)

    def establish(self):
        return services.establish_session_authority(None, email=EMAIL, password=self.secret)

    def test_outer_rollback_restores_previous_authority(self):
        old = self.establish()
        before = AccountSessionState.objects.values().get()
        with transaction.atomic():
            self.assertTrue(self.establish().generation != old.generation)
            self.assertFalse(AccountSessionState.objects.filter(generation=old.generation).exists())
            transaction.set_rollback(True)
        self.assertTrue(AccountSessionState.objects.values().get() == before)
        for administrative in (False, True):
            with transaction.atomic():
                if administrative:
                    self.assertTrue(services.revoke_all_user_sessions(user_id=self.user.pk))
                else:
                    self.assertTrue(services.revoke_session_if_current(
                        user_id=self.user.pk, generation=old.generation,
                    ))
                self.assertFalse(AccountSessionState.objects.exists())
                transaction.set_rollback(True)
            self.assertTrue(AccountSessionState.objects.values().get() == before)

    def test_first_login_locks_user_before_authentication_then_state_before_clock(self):
        with self.assertNumQueries(7) as queries:
            self.establish()
        statements = [item["sql"].upper() for item in queries.captured_queries]
        self.assertIn("FOR UPDATE", statements[1])
        self.assertIn("ACCOUNTS_USER", statements[1])
        self.assertIn("ACCOUNTS_USER", statements[2])
        self.assertIn("FOR UPDATE", statements[3])
        self.assertIn("ACCOUNTS_ACCOUNT_SESSION_STATE", statements[3])
        self.assertIn("CLOCK_TIMESTAMP()", statements[4])
