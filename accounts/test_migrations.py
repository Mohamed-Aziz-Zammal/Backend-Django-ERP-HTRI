from functools import wraps
from secrets import token_urlsafe

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase

from core.roles import PLANNER


# Test discovery precedes Django's switch to the test database.
APPLICATION_DATABASES = {db["NAME"] for db in settings.DATABASES.values()}
TEST_DATABASE = connection.creation._get_test_db_name()
OLD = ("accounts", "0001_initial")
NEW = ("accounts", "0002_enforce_user_email_integrity")
NAMES = {"accounts_user_email_uniq", "accounts_user_email_canonical_ck"}


def verify_test_database():
    if connection.vendor != "postgresql" or connection.settings_dict["NAME"] != TEST_DATABASE:
        raise RuntimeError("Base PostgreSQL de test requise.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), pg_backend_pid()")
        database, pid = cursor.fetchone()
    if database != TEST_DATABASE or database in APPLICATION_DATABASES:
        raise RuntimeError("Isolation de la base de test non vérifiée.")
    return pid


def migrate_to(target):
    verify_test_database()
    return MigrationExecutor(connection).migrate([target]).apps


def historical_schema(test):
    @wraps(test)
    def run(self, *args, **kwargs):
        # PostgreSQL rolls back DDL, migration records and fixtures together.
        with transaction.atomic():
            try:
                self.historical_apps = migrate_to(OLD)
                return test(self, *args, **kwargs)
            finally:
                transaction.set_rollback(True)
    return run


class EmailMigrationTests(TestCase):
    def assert_schema(self, applied):
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, "accounts_user")
        self.assertEqual(NAMES.intersection(constraints), NAMES if applied else set())
        self.assertEqual(NEW in MigrationExecutor(connection).loader.applied_migrations, applied)

    @historical_schema
    def test_forward_reverse_and_retry(self):
        users = self.historical_apps.get_model("accounts", "User").objects
        groups = self.historical_apps.get_model("auth", "Group").objects
        role, _ = groups.get_or_create(name=PLANNER)
        technical = groups.create(name="DEMO-AZIZ-technical")
        permission = self.historical_apps.get_model("auth", "Permission").objects.get(
            content_type__app_label="accounts", codename="view_user",
        )
        records = []
        for name, privileged in (("DEMO-AZIZ-admin", True), ("DEMO-AZIZ-staff", False)):
            user = users.create(
                username=name, email=f"{name.lower()}@example.test", password=make_password(token_urlsafe(24)),
                is_staff=privileged, is_superuser=privileged, is_active=True,
            )
            records.append(user)
        user.groups.add(role, technical)
        user.user_permissions.add(permission)
        for target in (NEW, OLD, NEW):
            apps = migrate_to(target)
            self.assert_schema(target == NEW)
            for original in records:
                saved = apps.get_model("accounts", "User").objects.get(pk=original.pk)
                self.assertTrue(saved.password == original.password)
                for field in ("username", "email", "is_active", "is_staff", "is_superuser"):
                    self.assertEqual(getattr(saved, field), getattr(original, field))
            self.assertCountEqual(saved.groups.values_list("pk", flat=True), [role.pk, technical.pk])
            self.assertEqual(list(saved.user_permissions.values_list("pk", flat=True)), [permission.pk])

    @historical_schema
    def test_preflight_blocks_until_manual_correction(self):
        users = self.historical_apps.get_model("accounts", "User").objects
        address = "demo-aziz-owner@example.test"
        users.create(username="DEMO-AZIZ-owner", email=address)
        # The NOT NULL historical field stores an omitted email as an empty string.
        other = users.create(username="DEMO-AZIZ-other", is_active=False)
        self.assertEqual(other.email, "")
        with self.assertRaisesRegex(RuntimeError, "absentes=1"):
            migrate_to(NEW)
        for raw, counts in (
            ("", (1, 0, 0, 0, 0)),
            ("\t \xa0", (1, 0, 0, 0, 0)),
            ("demo-aziz-invalid", (0, 1, 0, 0, 0)),
            (" DEMO-AZIZ-free@example.test ", (0, 0, 0, 1, 0)),
            (address, (0, 0, 0, 0, 1)),
            (address.upper(), (0, 0, 0, 1, 1)),
            ("demo-aziz-" + "İ" * 125, (0, 1, 1, 1, 0)),
        ):
            with self.subTest(counts=counts):
                users.filter(pk=other.pk).update(email=raw)
                before = list(users.order_by("pk").values_list("pk", "email", "is_active"))
                with self.assertRaises(RuntimeError) as error:
                    migrate_to(NEW)
                self.assertEqual(str(error.exception), (
                    "Migration bloquée. Adresses absentes={}, invalides={}, "
                    "trop longues={}, non canoniques={}, doublons={}.".format(*counts)
                ))
                self.assert_schema(False)
                self.assertEqual(list(users.order_by("pk").values_list("pk", "email", "is_active")), before)
        users.filter(pk=other.pk).update(email=address, is_active=True)
        with self.assertRaisesRegex(RuntimeError, "doublons=1"):
            migrate_to(NEW)
        users.filter(pk=other.pk).update(email="demo-aziz-fixed@example.test")
        migrate_to(NEW)
        self.assert_schema(True)
