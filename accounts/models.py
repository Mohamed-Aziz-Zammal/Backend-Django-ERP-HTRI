
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import router

from .email import validate_user_email


class User(AbstractUser):
    """
    Custom user model for HTRI ERP.
    Authentication and permissions are managed by Django.
    Business roles use Django Groups.
    """

    class Meta:
        db_table = "accounts_user"
        verbose_name = "Utilisateur"
        verbose_name_plural = "Utilisateurs"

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
