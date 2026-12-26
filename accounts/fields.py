from django.core.exceptions import ValidationError
from django.db import models

from .email import USER_EMAIL_ERROR_MESSAGES, _prepare_user_email


class AccountEmailField(models.EmailField):
    default_error_messages = USER_EMAIL_ERROR_MESSAGES

    def clean(self, value, model_instance):
        email = _prepare_user_email(value)
        if not email:
            raise ValidationError(self.error_messages["required"], code="required")
        return super().clean(email, model_instance)
