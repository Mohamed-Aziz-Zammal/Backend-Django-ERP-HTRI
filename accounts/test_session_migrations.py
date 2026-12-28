from secrets import token_urlsafe

from django.contrib.auth.hashers import make_password
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.db import DataError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from core.roles import PLANNER

from .models import AccountSessionState, User
from .test_migrations import NEW, NAMES, OLD, migrate_to, verify_test_database


LATEST = ("accounts", "0003_account_session_state")
TABLE = "accounts_account_session_state"
FUNCTION = "public.accounts_revoke_session_on_deactivation()"
TRIGGER = "accounts_user_revoke_on_deactivation"


class SessionMigrationTests(TestCase):
    def setUp(self):
        verify_test_database()

    def assert_schema(self, installed):
        applied = MigrationExecutor(connection).loader.applied_migrations
        self.assertIn(NEW, applied)
        self.assertEqual(LATEST in applied, installed)
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s) IS NOT NULL", ["public." + TABLE])
            self.assertEqual(cursor.fetchone()[0], installed)
            cursor.execute("""
                SELECT prosecdef, proconfig, prorettype = 'trigger'::regtype
                FROM pg_proc WHERE oid = to_regprocedure(%s)
            """, [FUNCTION])
            function = cursor.fetchone()
            cursor.execute("""
                SELECT tgenabled, tgtype, tgfoid = to_regprocedure(%s), pg_get_triggerdef(oid)
                FROM pg_trigger WHERE tgrelid = 'public.accounts_user'::regclass
                AND tgname = %s AND NOT tgisinternal
            """, [FUNCTION, TRIGGER])
            trigger = cursor.fetchone()
            constraints = connection.introspection.get_constraints(cursor, "accounts_user")
        self.assertEqual(NAMES.intersection(constraints), NAMES)
        if not installed:
            self.assertIsNone(trigger)
            self.assertIsNone(function)
            return
        self.assertEqual(function, (False, ["search_path=pg_catalog, pg_temp"], True))
        # pg_trigger.tgtype: row (1), update (16), neither BEFORE nor INSTEAD OF.
        self.assertEqual(trigger[:3], ("O", 17, True))
        definition = trigger[3].lower()
        self.assertIn("after update of is_active on", definition)
        self.assertIn("old.is_active is true", definition)
        self.assertIn("new.is_active is false", definition)

    def test_fresh_schema_columns_keys_and_indexes(self):
        self.assert_schema(True)
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT column_name, data_type, is_nullable FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
            """, [TABLE])
            self.assertCountEqual(cursor.fetchall(), [
                ("user_id", "bigint", "NO"),
                ("generation", "uuid", "NO"),
                ("authenticated_at", "timestamp with time zone", "NO"),
                ("last_activity_at", "timestamp with time zone", "NO"),
            ])
            keys = connection.introspection.get_constraints(cursor, TABLE)
            cursor.execute("SELECT count(*) FROM pg_indexes WHERE schemaname='public' AND tablename=%s",
                           [TABLE])
            self.assertEqual(cursor.fetchone()[0], 1)
        self.assertEqual([k["columns"] for k in keys.values() if k["primary_key"]], [["user_id"]])
        self.assertEqual([(k["columns"], k["foreign_key"]) for k in keys.values() if k["foreign_key"]],
                         [(["user_id"], ("accounts_user", "id"))])
        self.assertTrue(keys["accounts_session_activity_order_ck"]["check"])

    def test_reverse_forward_round_trip_preserves_users_and_sessions(self):
        apps = migrate_to(NEW)
        self.assert_schema(False)
        users = apps.get_model("accounts", "User").objects
        role, _ = apps.get_model("auth", "Group").objects.get_or_create(name=PLANNER)
        permission = apps.get_model("auth", "Permission").objects.get(
            content_type__app_label="accounts", codename="view_user",
        )
        records = []
        for i, active in enumerate((True, False)):
            name = f"DEMO-AZIZ-historical-{i}"
            user = users.create(
                username=name, email=f"{name.lower()}@example.test", is_active=active,
                is_staff=active, is_superuser=active, password=make_password(token_urlsafe(24)),
            )
            user.groups.add(role)
            user.user_permissions.add(permission)
            records.append(user)
        session = SessionStore()
        session["fixture"] = "DEMO-AZIZ-historical"
        session.create()
        for target in (LATEST, NEW, LATEST):
            apps = migrate_to(target)
            self.assert_schema(target == LATEST)
            for original in records:
                current = apps.get_model("accounts", "User").objects.get(pk=original.pk)
                self.assertTrue(current.password == original.password)
                for field in ("username", "email", "is_active", "is_staff", "is_superuser"):
                    self.assertEqual(getattr(current, field), getattr(original, field))
                self.assertEqual(list(current.groups.values_list("pk", flat=True)), [role.pk])
                self.assertEqual(list(current.user_permissions.values_list("pk", flat=True)), [permission.pk])
            self.assertTrue(Session.objects.filter(pk=session.session_key).exists())
            if target == LATEST:
                self.assertFalse(apps.get_model("accounts", "AccountSessionState").objects.exists())

        users = apps.get_model("accounts", "User").objects
        for value, constraint in (
            (records[1].email, "accounts_user_email_uniq"),
            (records[0].email.upper(), "accounts_user_email_canonical_ck"),
        ):
            with self.assertRaises(IntegrityError) as error, transaction.atomic():
                users.filter(pk=records[0].pk).update(email=value)
            self.assertEqual(error.exception.__cause__.diag.constraint_name, constraint)

    def test_historical_rollback_restores_latest_schema_and_recorder(self):
        self.assert_schema(True)
        with transaction.atomic():
            migrate_to(OLD)
            applied = MigrationExecutor(connection).loader.applied_migrations
            self.assertNotIn(NEW, applied)
            self.assertNotIn(LATEST, applied)
            migrate_to(NEW)
            self.assert_schema(False)
            transaction.set_rollback(True)
        self.assert_schema(True)

    def test_trigger_installation_failure_is_atomic(self):
        migrate_to(NEW)
        self.assert_schema(False)

        def fail_trigger(execute, sql, params, many, context):
            if sql.strip().startswith("CREATE TRIGGER " + TRIGGER):
                # Inject a real PostgreSQL statement failure inside the migration.
                return execute("SELECT 1 / 0", None, many, context)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(fail_trigger), self.assertRaises(DataError) as error:
            migrate_to(LATEST)
        self.assertEqual(error.exception.__cause__.sqlstate, "22012")
        self.assert_schema(False)
        migrate_to(LATEST)
        self.assert_schema(True)


class SessionForeignKeyTests(TransactionTestCase):
    def test_direct_user_delete_fails_at_deferred_constraint_check(self):
        verify_test_database()
        user = User.objects.create_user("DEMO-AZIZ-fk", "DEMO-AZIZ-fk@example.test")
        now = timezone.now()
        AccountSessionState.objects.create(user=user, authenticated_at=now, last_activity_at=now)
        with self.assertRaises(IntegrityError) as error:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("DELETE FROM public.accounts_user WHERE id = %s", [user.pk])
                self.assertEqual(cursor.rowcount, 1)
                self.assertTrue(AccountSessionState.objects.filter(pk=user.pk).exists())
        self.assertEqual(error.exception.__cause__.sqlstate, "23503")
        self.assertEqual(error.exception.__cause__.diag.table_name, TABLE)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())
        self.assertTrue(AccountSessionState.objects.filter(pk=user.pk).exists())
