from secrets import token_urlsafe

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from django.utils.deprecation import RemovedInDjango60Warning

from .email import USER_EMAIL_ERROR_MESSAGES
from .models import User


NAME = "DEMO-AZIZ-model"
RAW = "\tDEMO-AZIZ-Mail.First+Tag@ÉCOLE.example.test\u00a0"
CANONICAL = "demo-aziz-mail.first+tag@école.example.test"
OLD = "demo-aziz-old@example.test"


class UserCreationTests(TestCase):
    def test_direct_and_queryset_creation(self):
        user = User(username=NAME, email=RAW)
        with self.assertNumQueries(1):
            self.assertIsNone(user.save())
        self.assertEqual(user.email, CANONICAL)
        user.refresh_from_db()
        self.assertEqual(user.email, CANONICAL)
        with self.assertNumQueries(1):
            other = User.objects.create(username="DEMO-AZIZ-other", email=OLD.upper())
        self.assertEqual(other.email, OLD)
        other.refresh_from_db()
        self.assertEqual(other.email, OLD)

    def test_invalid_creations_never_write(self):
        for value, code in (
            (None, "required"), ("", "required"), (" \t\n", "required"),
            ("DEMO-AZIZ-invalid", "invalid"), (False, "invalid"),
            ("DEMO-AZIZ-" + "x" * 240 + "@example.test", "max_length"),
        ):
            with self.subTest(value=value), self.assertNumQueries(0):
                with self.assertRaises(ValidationError) as error:
                    User(username=NAME, email=value).save()
                self.assertEqual(error.exception.message_dict, {
                    "email": [USER_EMAIL_ERROR_MESSAGES[code]],
                })
                self.assertEqual(error.exception.error_dict["email"][0].code, code)
        self.assertFalse(User.objects.exists())

    def test_missing_email_on_creation(self):
        for create in (User.objects.create, User.objects.create_user, User.objects.create_superuser):
            with self.subTest(method=create.__name__), self.assertNumQueries(0):
                with self.assertRaises(ValidationError) as error:
                    create(username=NAME)
                self.assertEqual(error.exception.error_dict["email"][0].code, "required")
        self.assertFalse(User.objects.exists())

    def test_manager_passwords_and_flags(self):
        secret = token_urlsafe(24)
        with self.assertNumQueries(1):
            user = User.objects.create_user(NAME, RAW, secret)
        self.assertTrue(user.check_password(secret))
        self.assertNotEqual(user.password, secret)
        self.assertFalse(user.is_staff or user.is_superuser)
        user.refresh_from_db()
        self.assertEqual(user.email, CANONICAL)
        admin = User.objects.create_superuser("DEMO-AZIZ-admin", OLD.upper())
        admin.refresh_from_db()
        self.assertTrue(admin.is_staff and admin.is_superuser)
        self.assertFalse(admin.has_usable_password())
        self.assertEqual(admin.email, OLD)

    def test_manager_requirements(self):
        with self.assertRaises(ValueError):
            User.objects.create_user("", RAW)
        for flag in ("is_staff", "is_superuser"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                User.objects.create_superuser(NAME, RAW, **{flag: False})
        self.assertFalse(User.objects.exists())

    async def test_async_save(self):
        user = User(username=NAME, email=RAW)
        await user.asave()
        self.assertEqual(user.email, CANONICAL)
        user.email = ""
        with self.assertRaises(ValidationError):
            await user.asave(update_fields=["email"])
        await user.arefresh_from_db()
        self.assertEqual(user.email, CANONICAL)

    async def test_async_manager_creation(self):
        for create in (User.objects.acreate_user, User.objects.acreate_superuser):
            with self.assertRaises(ValidationError):
                await create(NAME, "DEMO-AZIZ-invalid")
        self.assertFalse(await User.objects.aexists())
        user = await User.objects.acreate_user(NAME, RAW)
        admin = await User.objects.acreate_superuser("DEMO-AZIZ-admin", OLD.upper())
        await user.arefresh_from_db()
        await admin.arefresh_from_db()
        self.assertEqual(user.email, CANONICAL)
        self.assertEqual(admin.email, OLD)
        self.assertTrue(admin.is_staff and admin.is_superuser)


class UserUpdateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(NAME, OLD)

    def test_full_and_partial_updates(self):
        for fields, expected in ((["email"], ""), (iter(["email", "first_name"]), NAME), (None, NAME)):
            with self.subTest(fields=fields):
                self.user.email = RAW
                self.user.first_name = NAME
                with self.assertNumQueries(1):
                    self.user.save(update_fields=fields)
                self.assertEqual(self.user.email, CANONICAL)
                self.user.refresh_from_db()
                self.assertEqual((self.user.email, self.user.first_name), (CANONICAL, expected))
                self.user.email = OLD
                self.user.first_name = ""
                self.user.save()

    def test_invalid_updates_preserve_database_values(self):
        self.user.email = "DEMO-AZIZ-invalid"
        self.user.first_name = NAME
        for fields in (None, ["email"], iter(["first_name", "email"])):
            with self.assertNumQueries(0), self.assertRaises(ValidationError) as error:
                self.user.save(update_fields=fields)
            self.assertEqual(error.exception.error_dict["email"][0].code, "invalid")
        self.user.refresh_from_db()
        self.assertEqual((self.user.email, self.user.first_name), (OLD, ""))

    def test_unrelated_updates_on_legacy_account(self):
        User.objects.filter(pk=self.user.pk).update(email="")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "")
        secret = token_urlsafe(24)
        self.user.set_password(secret)
        login = timezone.now()
        self.user.last_login = login
        self.user.is_active = False
        self.user.first_name = NAME
        for field in ("password", "last_login", "is_active", "first_name"):
            with self.subTest(field=field), self.assertNumQueries(1):
                self.user.save(update_fields=[field])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(secret))
        self.assertEqual(self.user.last_login, login)
        self.assertFalse(self.user.is_active)
        self.assertEqual(self.user.first_name, NAME)
        self.assertEqual(self.user.email, "")

    def test_excluded_email_is_untouched(self):
        self.user.email = RAW
        self.user.first_name = NAME
        with self.assertNumQueries(1):
            self.user.save(update_fields=iter(["first_name"]))
        self.assertEqual(self.user.email, RAW)
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.email), (NAME, OLD))

    def test_empty_and_invalid_save_arguments(self):
        self.user.email = ""
        with self.assertNumQueries(0):
            for fields in ([], (), set(), iter([])):
                self.user.save(update_fields=fields)
            with self.assertRaises(ValueError):
                self.user.save(update_fields=["email", "unknown"])
            with self.assertRaises(ValueError):
                self.user.save(force_insert=True, force_update=True)
            with self.assertRaises(ValueError):
                self.user.save(force_insert=True, update_fields=["email"])

    def test_positional_partial_save(self):
        self.user.email = ""
        self.user.first_name = NAME
        with self.assertWarns(RemovedInDjango60Warning):
            self.user.save(False, False, None, ["first_name"])
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.email), (NAME, OLD))

    def test_deferred_email_is_not_fetched(self):
        for queryset in (User.objects.only("id", "first_name"), User.objects.defer("email")):
            user = queryset.get(pk=self.user.pk)
            user.first_name += "x"
            with self.assertNumQueries(1):
                user.save()
            self.assertIn("email", user.get_deferred_fields())
            self.user.refresh_from_db()
            self.assertEqual(self.user.first_name, user.first_name)
            self.assertEqual(self.user.email, OLD)

    def test_assignment_to_deferred_email(self):
        user = User.objects.only("id", "first_name").get(pk=self.user.pk)
        user.email = ""
        with self.assertNumQueries(0), self.assertRaises(ValidationError):
            user.save()
        user.email = RAW
        with self.assertNumQueries(1):
            user.save(force_update=True)
        self.assertEqual(user.email, CANONICAL)
        user.refresh_from_db()
        self.assertEqual(user.email, CANONICAL)

    def test_explicitly_writing_deferred_email(self):
        User.objects.filter(pk=self.user.pk).update(email=RAW)
        user = User.objects.defer("email").get(pk=self.user.pk)
        with self.assertNumQueries(2):
            user.save(update_fields=["email"])
        self.assertEqual(user.email, CANONICAL)
        user.refresh_from_db()
        self.assertEqual(user.email, CANONICAL)
