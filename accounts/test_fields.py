from django.core.exceptions import ValidationError
from django.db.migrations.writer import MigrationWriter
from django.test import SimpleTestCase, TestCase
from django.utils.module_loading import import_string

from .email import USER_EMAIL_ERROR_MESSAGES
from .fields import AccountEmailField
from .models import User
from .test_migrations import historical_schema
from .test_email import ADDRESS, CANONICAL, INVALID_TYPES, boundary_address


INVALID_EMAILS = (
    (None, "required"), ("", "required"), (" \t", "required"),
    ("DEMO-AZIZ-invalid", "invalid"), (ADDRESS + "\0", "invalid"),
    (boundary_address(255), "max_length"),
    (boundary_address(254).replace("a", "İ", 1), "max_length"),
) + tuple((value, "invalid") for value in (*INVALID_TYPES, 42))


class AccountEmailFieldTests(SimpleTestCase):
    field = User._meta.get_field("email")

    def test_configuration(self):
        self.assertIsInstance(self.field, AccountEmailField)
        self.assertEqual(self.field.max_length, 254)
        self.assertFalse(self.field.blank)
        self.assertFalse(self.field.null)
        self.assertFalse(self.field.has_default())
        self.assertFalse(self.field.unique)

    def test_clean_without_database(self):
        for address in (ADDRESS, boundary_address(253), boundary_address(254)):
            self.assertEqual(self.field.clean(f" {address}\t", None), address.lower())

    def test_invalid_values(self):
        for value, code in INVALID_EMAILS:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError) as error:
                    self.field.clean(value, None)
                self.assertEqual(error.exception.messages, [USER_EMAIL_ERROR_MESSAGES[code]])
                self.assertEqual(error.exception.error_list[0].code, code)

    def test_additional_validator_receives_canonical_value(self):
        seen = []
        field = AccountEmailField(validators=[seen.append])
        field.clean(f" {ADDRESS} ", None)
        self.assertEqual(seen, [CANONICAL])

    def test_field_serialization(self):
        _, path, args, kwargs = self.field.deconstruct()
        self.assertEqual(path, "accounts.fields.AccountEmailField")
        rebuilt = import_string(path)(*args, **kwargs)
        self.assertEqual(MigrationWriter.serialize(rebuilt), MigrationWriter.serialize(self.field))


class UserFullCleanTests(TestCase):
    def setUp(self):
        self.user = User(username="DEMO-AZIZ-Ｆield", email=CANONICAL)
        self.user.set_unusable_password()

    def test_normalization_in_memory(self):
        for value in (CANONICAL, f" {ADDRESS} "):
            self.user.email = value
            self.user.full_clean()
            self.assertEqual(self.user.email, CANONICAL)
            self.assertEqual(self.user.username, "DEMO-AZIZ-Field")
        self.assertFalse(User.objects.exists())

    def test_single_field_error(self):
        for value, code in INVALID_EMAILS:
            with self.subTest(value=value):
                self.user.email = value
                with self.assertRaises(ValidationError) as error:
                    self.user.full_clean()
                self.assertEqual(error.exception.message_dict, {"email": [USER_EMAIL_ERROR_MESSAGES[code]]})
                self.assertEqual(error.exception.error_dict["email"][0].code, code)

    def test_unrelated_errors_survive(self):
        self.user.username = ""
        self.user.email = False
        with self.assertRaises(ValidationError) as error:
            self.user.full_clean()
        self.assertEqual(set(error.exception.error_dict), {"username", "email"})
        self.assertEqual(error.exception.error_dict["username"][0].code, "blank")

    def test_excluded_email_is_untouched(self):
        for value in (False, None, f" {ADDRESS} "):
            self.user.email = value
            self.user.full_clean(exclude=["email"])
            self.assertIs(self.user.email, value)
            self.assertEqual(self.user.username, "DEMO-AZIZ-Field")

    @historical_schema
    def test_exact_lookup_preserves_legacy_value(self):
        self.user.save()
        raw = f" {ADDRESS} "
        User.objects.filter(pk=self.user.pk).update(email=raw)
        self.assertTrue(User.objects.filter(email=raw).exists())
        self.assertFalse(User.objects.filter(email=CANONICAL).exists())
