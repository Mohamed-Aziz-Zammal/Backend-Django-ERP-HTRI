from django.apps import AppConfig
from django.contrib.admin.apps import AdminConfig


class ERPAdminConfig(AdminConfig):
    default_site = "accounts.admin_site.ERPAdminSite"


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'
