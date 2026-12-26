from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import (
    EmailValidator, MaxLengthValidator, ProhibitNullCharactersValidator,
)
from django.test import SimpleTestCase, TestCase

from .email import (
    USER_EMAIL_MAX_LENGTH, normalize_user_email, validate_email_availability,
    validate_user_email,
)
from .forms import AccountChangeForm, AccountCreationForm, UserEmailField
from .models import User
from .test_migrations import historical_schema


ADDRESS = "DEMO-AZIZ-Mail.First+Tag@Example.Test"
CANONICAL = "demo-aziz-mail.first+tag@example.test"
INVALID_TYPES = (0, False, [], {}, b"DEMO-AZIZ-mail@example.test")


def boundary_address(length):
    # Keep the local part and each domain label within their usual limits.
    local = "DEMO-AZIZ-".ljust(64, "a")
    return f"{local}@{'b' * 63}.{'c' * 63}.{'d' * (length - 206)}.example.test"


class UserEmailNormalizationTests(SimpleTestCase):
    def test_canonical_and_idempotent(self):
        for value in (CANONICAL, ADDRESS.upper(), ADDRESS, f"  {ADDRESS} ",
                      f"\t{ADDRESS}\t", f"\r\n{ADDRESS}\n", f"\u00a0{ADDRESS}\u00a0"):
            with self.subTest(value=value):
                email = normalize_user_email(value)
                self.assertEqual(email, CANONICAL)
                self.assertEqual(normalize_user_email(email), email)

    def test_missing_values(self):
        for value in (None, "", " \t\n\u00a0"):
            self.assertEqual(normalize_user_email(value), "")

    def test_internal_characters_without_syntax_validation(self):
        self.assertEqual(normalize_user_email(" DEMO-AZIZ-ẞ X "), "demo-aziz-ß x")

    def test_no_type_coercion(self):
        for value in INVALID_TYPES:
            with self.subTest(value=value), self.assertRaises(ValidationError) as error:
                normalize_user_email(value)
            self.assertEqual(error.exception.code, "invalid")


class UserEmailValidationTests(SimpleTestCase):
    def assert_rejected(self, value, code, message):
        for clean in (validate_user_email, UserEmailField().clean):
            with self.subTest(value=value, clean=clean.__qualname__):
                with self.assertRaises(ValidationError) as error:
                    clean(value)
                self.assertEqual(error.exception.messages, [message])
                self.assertEqual(error.exception.error_list[0].code, code)

    def test_required(self):
        for value in (None, "", " \t\n\u00a0"):
            self.assert_rejected(value, "required", "L’adresse électronique est obligatoire.")

    def test_invalid(self):
        for value in (*INVALID_TYPES, "DEMO-AZIZ-invalid", "@example.test", "DEMO-AZIZ-x@",
                      "DEMO-AZIZ-x y@example.test", "DEMO-AZIZ-x\x00@example.test"):
            self.assert_rejected(value, "invalid", "Saisissez une adresse électronique valide.")

    def test_valid_and_normalized(self):
        for value in (ADDRESS, "DEMO-AZIZ-Mail@ÉCOLE.example.test", boundary_address(254)):
            padded = f"\u00a0\t{value}\n "
            self.assertEqual(validate_user_email(padded), value.lower())
            self.assertEqual(UserEmailField().clean(padded), value.lower())
        self.assertEqual(len(boundary_address(254)), 254)

    def test_length_precedes_syntax(self):
        expanded = boundary_address(254).replace("b", "İ", 1)
        self.assertEqual(len(expanded.lower()), 255)
        self.assertEqual(len(boundary_address(255)), 255)
        for value in (boundary_address(255), expanded, "DEMO-AZIZ-" + "x" * 330 + "@example.test"):
            self.assert_rejected(
                value, "max_length", "L’adresse électronique ne doit pas dépasser 254 caractères.",
            )

    def test_admin_field_configuration(self):
        self.assertEqual(USER_EMAIL_MAX_LENGTH, User._meta.get_field("email").max_length)
        for form in (AccountCreationForm, AccountChangeForm):
            field = form.base_fields["email"]
            self.assertIsInstance(field, UserEmailField)
            self.assertTrue(field.required)
            self.assertIsInstance(field.widget, forms.EmailInput)
            self.assertEqual(field.max_length, USER_EMAIL_MAX_LENGTH)
            for validator in (EmailValidator, MaxLengthValidator, ProhibitNullCharactersValidator):
                self.assertTrue(any(isinstance(v, validator) for v in field.validators))


class UserEmailAvailabilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="DEMO-AZIZ-owner", email=CANONICAL)
        cls.other = User.objects.create_user(
            username="DEMO-AZIZ-other", email="demo-aziz-other@example.test",
        )

    def test_available_and_self_exclusion(self):
        with self.assertNumQueries(1):
            self.assertIsNone(validate_email_availability(
                "demo-aziz-free@example.test", queryset=User.objects.all(),
            ))
        with self.assertNumQueries(1):
            self.assertIsNone(validate_email_availability(
                CANONICAL, queryset=User.objects.all(), exclude_pk=self.owner.pk,
            ))

    def test_canonical_duplicate_preserves_stored_value(self):
        self.assert_duplicate_preserved(CANONICAL)

    @historical_schema
    def test_legacy_duplicates_preserve_stored_values(self):
        for stored in (ADDRESS, f" {ADDRESS} ", f"\t{ADDRESS}\t", f"\u00a0{ADDRESS}\u00a0"):
            with self.subTest(stored=stored):
                User.objects.filter(pk=self.owner.pk).update(email=stored)
                self.assert_duplicate_preserved(stored)

    def assert_duplicate_preserved(self, stored):
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, stored)
        with self.assertNumQueries(1), self.assertRaises(ValidationError) as error:
            validate_email_availability(
                CANONICAL, queryset=User.objects.all(), exclude_pk=self.other.pk,
            )
        self.assertEqual(error.exception.code, "unique")
        self.assertEqual(
            error.exception.messages, ["Cette adresse électronique est déjà utilisée."],
        )
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, stored)

    def test_inactive_reservation_and_queryset_scope(self):
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        with self.assertNumQueries(1):
            self.assertIsNone(validate_email_availability(
                CANONICAL, queryset=User.objects.filter(is_active=True),
            ))
        form = AccountChangeForm(
            data={"email": ADDRESS, "roles_present": "1", "account_status": "active"},
            instance=self.other,
        )
        with self.assertNumQueries(1):
            self.assertFalse(form.is_valid())
        self.assertTrue(form.has_error("email", "unique"))

    def test_invalid_email_skips_availability(self):
        form = AccountChangeForm(
            data={"email": boundary_address(255), "roles_present": "1", "account_status": "active"},
            instance=self.other,
        )
        with self.assertNumQueries(0):
            self.assertFalse(form.is_valid())
        self.assertTrue(form.has_error("email", "max_length"))
