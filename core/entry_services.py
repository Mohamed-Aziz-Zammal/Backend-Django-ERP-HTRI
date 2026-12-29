"""Persistence shared by the customer and logistics entry endpoints."""
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError


@contextmanager
def entry_transaction():
    try:
        with transaction.atomic():
            yield
    except ProtectedError as exc:
        raise ValidationError("Suppression impossible : cet élément est encore utilisé.") from exc
    except IntegrityError as exc:
        cause = exc.__cause__
        code = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
        if code == "23505":
            raise ValidationError("Cette référence ou association existe déjà.") from exc
        if code == "23503":
            raise ValidationError("Une liaison a changé. Actualisez les données.") from exc
        raise


def save_entry(instance, values):
    for field, value in values.items():
        setattr(instance, field, value)
    instance.full_clean()
    instance.save()
    return instance

