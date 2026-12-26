from django.contrib.auth.models import UserManager

from .email import normalize_user_email


class AccountUserManager(UserManager):
    @classmethod
    def normalize_email(cls, email):
        return normalize_user_email(email)
