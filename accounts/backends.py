from django.contrib.auth.backends import BaseBackend, ModelBackend
from django.contrib.auth.hashers import make_password, verify_password
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.views.decorators.debug import sensitive_variables

from .authentication import validate_application_credentials
from .models import User


class ApplicationEmailBackend(BaseBackend):
    @sensitive_variables()
    def authenticate(
        self, request: HttpRequest | None, *, application_email: str, password: str,
    ) -> User | None:
        # Direct calls through Django can bypass the application service.
        try:
            email, password = validate_application_credentials(application_email, password)
        except ValidationError:
            return None

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            # Match ModelBackend's dummy work for unknown accounts.
            make_password(password)
            return None

        valid, needs_upgrade = verify_password(password, user.password)
        if not valid or not ModelBackend().user_can_authenticate(user):
            return None

        if needs_upgrade:
            # Hash outside the write lock. Only replace the exact credentials
            # verified above, without triggering an intentional password change.
            upgraded = make_password(password)
            updated = User.objects.filter(
                pk=user.pk, email=email, is_active=True, password=user.password,
            ).update(password=upgraded)
            if not updated:
                return None
            user.password = upgraded
        return user

    def get_user(self, user_id: int | str) -> User | None:
        return ModelBackend().get_user(user_id)
