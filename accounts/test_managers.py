from django.core.exceptions import ValidationError
from django.db.migrations.writer import MigrationWriter
from django.test import TestCase
from django.utils.module_loading import import_string

from .email import USER_EMAIL_ERROR_MESSAGES, normalize_user_email
from .managers import AccountUserManager
from .models import User
from .test_email import ADDRESS, CANONICAL, INVALID_TYPES, boundary_address


NAME = "DEMO-AZIZ-manager"


class AccountUserManagerTests(TestCase):
    def test_normalization_without_queries(self):
        with self.assertNumQueries(0):
            for normalize in (normalize_user_email, User.objects.normalize_email):
                self.assertEqual(normalize(f"  {ADDRESS}\t"), CANONICAL)
                for value in (None, "", "  "):
                    self.assertEqual(normalize(value), "")
                self.assertEqual(normalize(" DEMO-AZIZ-invalid "), "demo-aziz-invalid")

    def test_invalid_types_before_save(self):
        for value in (*INVALID_TYPES, 42):
            with self.subTest(value=value), self.assertNumQueries(0):
                for create in (User.objects.create_user, User.objects.create_superuser):
                    with self.assertRaises(ValidationError) as error:
                        create(NAME, value)
                    self.assertEqual(error.exception.code, "invalid")
                    self.assertEqual(error.exception.messages, [USER_EMAIL_ERROR_MESSAGES["invalid"]])
        self.assertFalse(User.objects.exists())

    def test_invalid_strings_and_missing_values_at_save(self):
        for value, code in (
            (None, "required"), ("", "required"), (" \t", "required"),
            ("DEMO-AZIZ-invalid", "invalid"), (boundary_address(255), "max_length"),
        ):
            with self.subTest(value=value), self.assertNumQueries(0):
                with self.assertRaises(ValidationError) as error:
                    User.objects.create_user(NAME, value)
                self.assertEqual(error.exception.message_dict, {"email": [USER_EMAIL_ERROR_MESSAGES[code]]})
                self.assertEqual(error.exception.error_dict["email"][0].code, code)
        self.assertFalse(User.objects.exists())

    def test_maximum_canonical_length(self):
        address = boundary_address(254)
        with self.assertNumQueries(1):
            user = User.objects.create_user(NAME, f" {address.upper()} ")
        user.refresh_from_db()
        self.assertEqual(user.email, address.lower())
        self.assertFalse(user.has_usable_password())

    async def test_async_type_errors(self):
        for create in (User.objects.acreate_user, User.objects.acreate_superuser):
            with self.assertRaises(ValidationError) as error:
                await create(NAME, False)
            self.assertEqual(error.exception.code, "invalid")
        self.assertFalse(await User.objects.aexists())

    def test_manager_serialization(self):
        manager = User.objects
        self.assertIsInstance(manager, AccountUserManager)
        self.assertTrue(manager.use_in_migrations)
        _, path, _, args, kwargs = manager.deconstruct()
        self.assertEqual(path, "accounts.managers.AccountUserManager")
        self.assertEqual(MigrationWriter.serialize(manager)[0], f"{path}()")
        self.assertEqual(import_string(path)(*args, **kwargs).deconstruct(), manager.deconstruct())
