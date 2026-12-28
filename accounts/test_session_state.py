import uuid
from datetime import timedelta, timezone as dt_timezone

from django.contrib import admin
from django.contrib.auth.models import Permission
from django.db import IntegrityError, models, transaction
from django.test import TestCase
from django.utils import timezone

from .models import AccountSessionState, User
from .test_migrations import verify_test_database


class SessionStateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        verify_test_database()
        cls.user = User.objects.create_user("DEMO-AZIZ-state", "DEMO-AZIZ-state@example.test")
        cls.now = timezone.now()

    def create_state(self, user):
        return AccountSessionState.objects.create(
            user=user, authenticated_at=self.now, last_activity_at=self.now,
        )

    def test_creation_is_lazy_for_all_users(self):
        User.objects.create_superuser("DEMO-AZIZ-root", "DEMO-AZIZ-root@example.test")
        self.assertFalse(AccountSessionState.objects.exists())
        self.assertTrue(self.user.is_active)
        with self.assertRaises(AccountSessionState.DoesNotExist):
            _ = self.user.session_state

    def test_model_metadata_and_no_automatic_permissions(self):
        meta = AccountSessionState._meta
        self.assertEqual(meta.db_table, "accounts_account_session_state")
        self.assertEqual([field.name for field in meta.fields], [
            "user", "generation", "authenticated_at", "last_activity_at",
        ])
        self.assertFalse(any(field.null for field in meta.fields))
        self.assertEqual(meta.pk.name, "user")
        self.assertTrue(meta.pk.one_to_one)
        self.assertIs(meta.pk.remote_field.model, User)
        self.assertIs(meta.pk.remote_field.on_delete, models.CASCADE)
        self.assertIs(meta.get_field("generation").default, uuid.uuid4)
        self.assertEqual(meta.default_permissions, ())
        self.assertFalse(Permission.objects.filter(
            content_type__app_label="accounts", content_type__model=meta.model_name,
        ).exists())
        self.assertFalse(admin.site.is_registered(AccountSessionState))

    def test_one_row_per_user(self):
        state = self.create_state(self.user)
        self.assertEqual(state.pk, self.user.pk)
        self.assertEqual(User.objects.get(pk=self.user.pk).session_state, state)
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            self.create_state(self.user)
        self.assertEqual(error.exception.__cause__.diag.sqlstate, "23505")
        self.assertTrue(AccountSessionState.objects.get().generation == state.generation)

    def test_fresh_generation_on_recreation(self):
        first = self.create_state(self.user)
        self.assertEqual(first.generation.version, 4)
        first.delete()
        second = self.create_state(self.user)
        self.assertEqual(second.generation.version, 4)
        self.assertNotEqual(first.generation, second.generation)

    def test_replacement_and_deletion_are_user_specific(self):
        other = User.objects.create_user("DEMO-AZIZ-other", "DEMO-AZIZ-other@example.test")
        control = self.create_state(other)
        state = self.create_state(self.user)
        generation = uuid.uuid4()
        later = self.now + timedelta(minutes=1)
        state.generation = generation
        state.authenticated_at = state.last_activity_at = later
        state.save(update_fields=["generation", "authenticated_at", "last_activity_at"])
        state.refresh_from_db()
        self.assertEqual(state.generation, generation)
        self.assertEqual((state.authenticated_at, state.last_activity_at), (later, later))
        self.assertEqual(AccountSessionState.objects.count(), 2)
        state.delete()
        self.assertEqual(AccountSessionState.objects.get().generation, control.generation)

    def test_equal_aware_timestamps_and_order_constraint(self):
        self.now = self.now.astimezone(dt_timezone(timedelta(hours=1)))
        state = self.create_state(self.user)
        state.refresh_from_db()
        self.assertTrue(timezone.is_aware(state.authenticated_at))
        self.assertEqual((state.authenticated_at, state.last_activity_at), (self.now, self.now))
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            AccountSessionState.objects.filter(pk=state.pk).update(
                last_activity_at=self.now - timedelta(microseconds=1),
            )
        self.assertEqual(error.exception.__cause__.diag.constraint_name, "accounts_session_activity_order_ck")
        state.refresh_from_db()
        self.assertEqual(state.last_activity_at, self.now)

    def test_orm_user_deletion_cascades(self):
        state = self.create_state(self.user)
        self.user.delete()
        self.assertFalse(AccountSessionState.objects.filter(pk=state.pk).exists())
