from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.views.decorators.debug import sensitive_variables

from .email import validate_user_email
from .models import User


@sensitive_variables()
def validate_application_credentials(
    email: str | None = None, password: str | None = None,
) -> tuple[str, str]:
    errors = {}
    try:
        email = validate_user_email(email)
    except ValidationError as error:
        errors["email"] = error

    if password is None or password == "":
        errors["password"] = ValidationError("Le mot de passe est obligatoire.", code="required")
    elif not isinstance(password, str):
        errors["password"] = ValidationError("Le mot de passe doit être une chaîne.", code="invalid")

    if errors:
        raise ValidationError(errors)
    return email, password


@sensitive_variables()
def authenticate_application_user(
    request: HttpRequest | None, *, email: str | None = None, password: str | None = None,
) -> User | None:
    canonical_email, password = validate_application_credentials(email, password)
    return authenticate(request, application_email=canonical_email, password=password)
