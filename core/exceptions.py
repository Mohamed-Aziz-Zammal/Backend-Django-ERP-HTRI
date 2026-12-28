from django.core.exceptions import NON_FIELD_ERRORS, ValidationError as DjangoValidationError
from rest_framework.exceptions import NotAuthenticated, PermissionDenied, ValidationError
from rest_framework.settings import api_settings
from rest_framework.views import exception_handler


def custom_exception_handler(exc, context):
    from accounts.session_http import api_error, csrf_failure, session_error
    from accounts.session_services import SessionStatus

    if isinstance(exc, NotAuthenticated):
        return session_error(getattr(context["request"], "authority_status", SessionStatus.UNAUTHENTICATED))
    if isinstance(exc, PermissionDenied):
        if str(exc.detail).startswith("CSRF Failed:"):
            return csrf_failure(context["request"])
        return api_error("permission_denied", "Vous ne disposez pas des autorisations nécessaires.")
    if isinstance(exc, DjangoValidationError):
        key = api_settings.NON_FIELD_ERRORS_KEY
        if hasattr(exc, "error_dict"):
            detail = exc.message_dict
            if NON_FIELD_ERRORS in detail:
                messages = detail.pop(NON_FIELD_ERRORS)
                detail.setdefault(key, []).extend(messages)
        else:
            detail = {key: exc.messages}
        exc = ValidationError(detail)

    return exception_handler(exc, context)
