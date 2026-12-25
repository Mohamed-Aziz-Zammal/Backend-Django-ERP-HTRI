from django.core.exceptions import ValidationError
from django.core.validators import (
    EmailValidator, MaxLengthValidator, ProhibitNullCharactersValidator,
)
from django.db.models import F, Func, QuerySet, Value
from django.db.models.functions import Lower


USER_EMAIL_MAX_LENGTH = 254
USER_EMAIL_ERROR_MESSAGES = {
    "required": "L’adresse électronique est obligatoire.",
    "invalid": "Saisissez une adresse électronique valide.",
    "max_length": (
        f"L’adresse électronique ne doit pas dépasser {USER_EMAIL_MAX_LENGTH} caractères."
    ),
    "unique": "Cette adresse électronique est déjà utilisée.",
}

_check_length = MaxLengthValidator(USER_EMAIL_MAX_LENGTH, USER_EMAIL_ERROR_MESSAGES["max_length"])
_check_nulls = ProhibitNullCharactersValidator(USER_EMAIL_ERROR_MESSAGES["invalid"], code="invalid")
_check_syntax = EmailValidator(USER_EMAIL_ERROR_MESSAGES["invalid"])


def normalize_user_email(value: str | None) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(USER_EMAIL_ERROR_MESSAGES["invalid"], code="invalid")
    return value.strip().lower()


def _prepare_user_email(value: str | None) -> str:
    """Reject length and null errors before Django aggregates syntax errors."""
    email = normalize_user_email(value)
    if email:
        _check_length(email)
        _check_nulls(email)
    return email


def validate_user_email(value: str | None) -> str:
    email = _prepare_user_email(value)
    if not email:
        raise ValidationError(USER_EMAIL_ERROR_MESSAGES["required"], code="required")
    _check_syntax(email)
    return email


def validate_email_availability(
    email: str, *, queryset: QuerySet, exclude_pk: int | None = None,
) -> None:
    """Check an already normalized, syntax-validated email without reserving it."""
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    # Transitional PostgreSQL comparison for padded legacy addresses.
    trimmed = Func(
        F("email"), Value("^[[:space:]\u00a0]+|[[:space:]\u00a0]+$"),
        Value(""), Value("g"), function="REGEXP_REPLACE",
    )
    users = queryset.alias(normalized_email=Lower(trimmed))
    if users.filter(normalized_email=email).exists():
        raise ValidationError(USER_EMAIL_ERROR_MESSAGES["unique"], code="unique")
