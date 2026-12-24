from django.core.exceptions import NON_FIELD_ERRORS, ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError
from rest_framework.settings import api_settings
from rest_framework.views import exception_handler


def custom_exception_handler(exc, context):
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
