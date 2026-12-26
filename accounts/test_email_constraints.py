from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from .email import USER_EMAIL_ERROR_MESSAGES
from .forms import AccountChangeForm
from .models import EMAIL_WHITESPACE, User


ADDRESS = "demo-aziz-storage@example.test"


class EmailConstraintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user("DEMO-AZIZ-owner", ADDRESS, is_active=False)
        cls.user = User.objects.create_user("DEMO-AZIZ-target", "demo-aziz-target@example.test")

    def assert_rejected(self, value, constraint="accounts_user_email_canonical_ck"):
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            User.objects.filter(pk=self.user.pk).update(email=value, first_name="DEMO-AZIZ-changed")
        diag = error.exception.__cause__.diag
        self.assertEqual(diag.table_name, "accounts_user")
        self.assertEqual(diag.constraint_name, constraint)
        self.assertEqual(diag.sqlstate, "23505" if constraint.endswith("_uniq") else "23514")
        self.user.refresh_from_db()
        self.assertEqual((self.user.email, self.user.first_name), ("demo-aziz-target@example.test", ""))

    def test_storage_check(self):
        self.assertEqual(len(set(EMAIL_WHITESPACE)), 29)
        for value in ("", " \t\n", "Demo-aziz@example.test", "demo-aziz@Example.test"):
            self.assert_rejected(value)
        for char in EMAIL_WHITESPACE:
            with self.subTest(codepoint=ord(char)):
                self.assert_rejected(char + "demo-aziz-free@example.test")
                self.assert_rejected("demo-aziz-free@example.test" + char)

    def test_bulk_insert_is_atomic(self):
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            User.objects.bulk_create([
                User(username="DEMO-AZIZ-first", email="demo-aziz-first@example.test"),
                User(username="DEMO-AZIZ-second", email=""),
            ])
        self.assertEqual(error.exception.__cause__.diag.constraint_name, "accounts_user_email_canonical_ck")
        self.assertEqual(User.objects.count(), 2)

    def test_unicode_and_unchanged_address(self):
        # U3 leaves syntax and non-ASCII case conversion to supported application writes.
        self.user.email = " DEMO-AZIZ-user@ÉCOLE.example.test "
        self.user.save()
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "demo-aziz-user@école.example.test")
        self.user.full_clean()
        self.user.save(update_fields=["email"])

    def test_active_and_inactive_reservations(self):
        for active in (False, True):
            User.objects.filter(pk=self.owner.pk).update(is_active=active)
            self.assert_rejected(ADDRESS, "accounts_user_email_uniq")
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            User.objects.create_user("DEMO-AZIZ-new", f" {ADDRESS.upper()} ")
        self.assertEqual(error.exception.__cause__.diag.constraint_name, "accounts_user_email_uniq")
        self.assertEqual(User.objects.count(), 2)

    def test_named_unique_error_on_email(self):
        self.user.email = ADDRESS.upper()
        with self.assertRaises(ValidationError) as error:
            self.user.full_clean()
        self.assertEqual(error.exception.message_dict, {"email": [USER_EMAIL_ERROR_MESSAGES["unique"]]})
        self.assertEqual(error.exception.error_dict["email"][0].code, "unique")

    def test_valid_form_queries(self):
        form = AccountChangeForm(instance=self.user, data={
            "email": ADDRESS.replace("storage", "free"), "roles_present": "1", "account_status": "active",
        })
        with CaptureQueriesContext(connection) as queries:
            self.assertTrue(form.is_valid(), form.errors)
        print(f"Valid account change queries: {len(queries)}")
        self.assertTrue(any("REGEXP_REPLACE" in q["sql"] for q in queries))
        self.assertTrue(any("BTRIM" in q["sql"] for q in queries))

    def test_schema(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT is_nullable, character_maximum_length
                FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'accounts_user'
                  AND column_name = 'email'
            """)
            self.assertEqual(cursor.fetchone(), ("NO", 254))
            constraints = connection.introspection.get_constraints(cursor, "accounts_user")
        self.assertEqual([
            name for name, item in constraints.items()
            if item["unique"] and item["columns"] == ["email"]
        ], ["accounts_user_email_uniq"])
