import uuid

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, router

from .email import USER_EMAIL_ERROR_MESSAGES, USER_EMAIL_MAX_LENGTH, validate_user_email
from .fields import AccountEmailField
from .managers import AccountUserManager


# Frozen Python whitespace set. U3 only checks ASCII case in PostgreSQL.
EMAIL_WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


class User(AbstractUser):
    """
    Custom user model for HTRI ERP.
    Authentication and permissions are managed by Django.
    Business roles use Django Groups.
    """

    email = AccountEmailField(
        "Adresse électronique", max_length=USER_EMAIL_MAX_LENGTH, blank=False, null=False,
    )
    objects = AccountUserManager()

    class Meta:
        db_table = "accounts_user"
        verbose_name = "Utilisateur"
        verbose_name_plural = "Utilisateurs"
        constraints = [
            models.UniqueConstraint(
                fields=["email"], name="accounts_user_email_uniq",
                violation_error_code="unique",
                violation_error_message=USER_EMAIL_ERROR_MESSAGES["unique"],
            ),
            models.CheckConstraint(
                name="accounts_user_email_canonical_ck",
                condition=(
                    ~models.Q(email="")
                    & models.Q(email=models.Func(
                        "email", models.Value(EMAIL_WHITESPACE),
                        function="BTRIM", output_field=models.CharField(),
                    ))
                    & models.Q(email=models.Func(
                        "email", models.Value("ABCDEFGHIJKLMNOPQRSTUVWXYZ"), models.Value(""),
                        function="TRANSLATE", output_field=models.CharField(),
                    ))
                ),
                violation_error_code="invalid",
                violation_error_message=USER_EMAIL_ERROR_MESSAGES["invalid"],
            ),
        ]

    def clean(self):
        # Keep username normalization. AbstractUser.clean() would normalize
        # email again even when the field failed validation or was excluded.
        AbstractBaseUser.clean(self)

    def save(self, *args, force_insert=False, force_update=False, using=None, update_fields=None):
        # Preserve Django 5.2's deprecated positional arguments and warnings.
        if args:
            force_insert, force_update, using, update_fields = self._parse_save_params(
                *args, method_name="save", force_insert=force_insert,
                force_update=force_update, using=using, update_fields=update_fields,
            )

        fields = self._meta._non_pk_concrete_field_names
        if update_fields is not None:
            update_fields = frozenset(update_fields)
            # Leave invalid field names and incompatible arguments to Django.
            write_email = "email" in update_fields and update_fields <= fields
        elif "email" in self.get_deferred_fields():
            using = using or router.db_for_write(type(self), instance=self)
            # Django restricts same-database updates to loaded non-PK fields
            # only when at least one such field is loaded.
            write_email = force_insert or using != self._state.db or fields.isdisjoint(self.__dict__)
        else:
            write_email = True

        if write_email and not (force_insert and (force_update or update_fields)):
            try:
                self.email = validate_user_email(self.email)
            except ValidationError as error:
                raise ValidationError({"email": error}) from error

        return super().save(
            force_insert=force_insert, force_update=force_update,
            using=using, update_fields=update_fields,
        )


class AccountSessionState(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.CASCADE,
        related_name="session_state", verbose_name="Utilisateur",
    )
    generation = models.UUIDField("Génération", default=uuid.uuid4)
    authenticated_at = models.DateTimeField("Date d’authentification")
    last_activity_at = models.DateTimeField("Dernière activité")

    class Meta:
        db_table = "accounts_account_session_state"
        verbose_name = "État de session"
        verbose_name_plural = "États de session"
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                name="accounts_session_activity_order_ck",
                condition=models.Q(last_activity_at__gte=models.F("authenticated_at")),
            ),
        ]


class ConnectionPeriod(models.Model):
    """One period per login, without session keys, tokens or activity content."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="connections")
    started_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True)
    final_activity_at = models.DateTimeField(null=True)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["user"], condition=models.Q(closed_at=None),
                                    name="accounts_one_open_connection"),
        ]
