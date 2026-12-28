from secrets import token_urlsafe

from accounts.testing import force_session
from django.contrib.auth.hashers import identify_hasher, make_password
from django.contrib.auth.models import Group, Permission
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.roles import ALL_ROLES, PLANNER

from .authentication import authenticate_application_user
from .models import AccountSessionState, User
from .test_migrations import verify_test_database


def create_state(user):
    now = timezone.now()
    return AccountSessionState.objects.create(
        user=user, authenticated_at=now, last_activity_at=now,
    )


class DeactivationTriggerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        verify_test_database()
        cls.user = User.objects.create_user("DEMO-AZIZ-agent", "DEMO-AZIZ-agent@example.test")
        cls.admin = User.objects.create_superuser("DEMO-AZIZ-admin", "DEMO-AZIZ-admin@example.test")
        cls.state = create_state(cls.user)
        cls.control = create_state(cls.admin)

    def assert_revoked(self):
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.assertFalse(AccountSessionState.objects.filter(pk=self.user.pk).exists())
        self.assertEqual(AccountSessionState.objects.get(pk=self.admin.pk).generation, self.control.generation)

    def test_admin_employee_deactivation_preserves_access_assignments(self):
        roles = {name: Group.objects.create(name=name) for name in ALL_ROLES}
        technical = Group.objects.create(name="DEMO-AZIZ-technical")
        self.user.groups.add(technical, roles[PLANNER])
        permission = Permission.objects.get(content_type__app_label="accounts", codename="view_user")
        self.user.user_permissions.add(permission)
        force_session(self.client, self.admin)
        response = self.client.post(reverse("admin:accounts_user_change", args=[self.user.pk]), {
            "email": self.user.email, "roles_present": "1", "account_status": "inactive",
            "business_roles": [roles[PLANNER].pk],
        })
        self.assertEqual(response.status_code, 302)
        self.assert_revoked()
        self.assertSetEqual(set(self.user.groups.all()), {technical, roles[PLANNER]})
        self.assertEqual(list(self.user.user_permissions.all()), [permission])
        self.assertFalse(self.user.has_perm("accounts.view_user"))

    def test_full_save(self):
        self.user.is_active = False
        self.user.save()
        self.assert_revoked()

    def test_partial_save(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assert_revoked()

    def test_repeated_update_and_reactivation(self):
        users = User.objects.filter(pk=self.user.pk)
        users.update(is_active=False)
        self.assert_revoked()
        users.update(is_active=False)
        self.assert_revoked()
        users.update(is_active=True)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertFalse(AccountSessionState.objects.filter(pk=self.user.pk).exists())

    def test_bulk_update_only_revokes_deactivated_user(self):
        self.user.is_active = False
        User.objects.bulk_update([self.user, self.admin], ["is_active"])
        self.assert_revoked()

    def test_direct_sql(self):
        verify_test_database()
        with connection.cursor() as cursor:
            cursor.execute("UPDATE public.accounts_user SET is_active = %s WHERE id = %s",
                           [False, self.user.pk])
        self.assert_revoked()

    def test_unrelated_writes_preserve_state(self):
        self.user.first_name = "DEMO-AZIZ-Updated"
        self.user.email = "DEMO-AZIZ-updated@example.test"
        self.user.last_login = timezone.now()
        self.user.save(update_fields=["first_name", "email", "last_login"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "demo-aziz-updated@example.test")
        self.assertEqual(self.user.session_state.generation, self.state.generation)

    def test_multirow_update_with_missing_and_already_inactive_states(self):
        missing = User.objects.create_user("DEMO-AZIZ-none", "DEMO-AZIZ-none@example.test")
        inactive = User.objects.create_user(
            "DEMO-AZIZ-inactive", "DEMO-AZIZ-inactive@example.test", is_active=False,
        )
        # A deliberately synthetic sentinel distinguishes false-to-false from a transition.
        sentinel = create_state(inactive)
        other = User.objects.create_user("DEMO-AZIZ-other", "DEMO-AZIZ-other@example.test")
        create_state(other)
        batch = User.objects.filter(pk__in=[self.user.pk, other.pk, inactive.pk, missing.pk])
        self.assertEqual(batch.update(is_active=False), 4)
        self.assertFalse(batch.filter(is_active=True).exists())
        self.assert_revoked()
        self.assertSetEqual(set(AccountSessionState.objects.values_list("generation", flat=True)),
                            {sentinel.generation, self.control.generation})

    def test_update_or_create(self):
        _, created = User.objects.update_or_create(pk=self.user.pk, defaults={"is_active": False})
        self.assertFalse(created)
        self.assert_revoked()

    @override_settings(PASSWORD_HASHERS=[
        "django.contrib.auth.hashers.PBKDF2PasswordHasher",
        "django.contrib.auth.hashers.MD5PasswordHasher",
    ])
    def test_technical_hash_upgrade_preserves_state(self):
        secret = token_urlsafe(24)
        self.user.password = make_password(secret, hasher="md5")
        self.user.save(update_fields=["password"])
        result = authenticate_application_user(None, email=self.user.email, password=secret)
        self.assertEqual(result, self.user)
        self.user.refresh_from_db()
        self.assertEqual(identify_hasher(self.user.password).algorithm, "pbkdf2_sha256")
        self.assertEqual(self.user.session_state.generation, self.state.generation)

    def test_privileged_user_orm_deactivation(self):
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff and self.admin.is_superuser)
        self.assertFalse(self.admin.is_active)
        self.assertEqual(AccountSessionState.objects.get().generation, self.state.generation)


class TriggerTransactionTests(TransactionTestCase):
    def setUp(self):
        verify_test_database()
        self.user = User.objects.create_user("DEMO-AZIZ-tx", "DEMO-AZIZ-tx@example.test")
        self.state = create_state(self.user)

    def test_commit_deactivation_and_reactivation(self):
        with transaction.atomic():
            users = User.objects.filter(pk=self.user.pk)
            users.update(is_active=False)
            users.update(is_active=True)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertFalse(AccountSessionState.objects.filter(pk=self.user.pk).exists())

    def test_rollback_restores_original_state(self):
        before = AccountSessionState.objects.values().get(pk=self.user.pk)
        with transaction.atomic():
            User.objects.filter(pk=self.user.pk).update(is_active=False)
            self.assertFalse(AccountSessionState.objects.filter(pk=self.user.pk).exists())
            transaction.set_rollback(True)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertEqual(AccountSessionState.objects.values().get(pk=self.user.pk), before)
