
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """
    Custom user model for HTRI ERP.
    Authentication and permissions are managed by Django.
    Business roles are linked through the HTRI roles tables.
    """

    class Meta:
        db_table = "accounts_user"
        verbose_name = "Utilisateur"
        verbose_name_plural = "Utilisateurs"
