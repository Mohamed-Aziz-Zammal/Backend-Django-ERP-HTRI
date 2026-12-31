from django.urls import path, re_path
from .management_api import Accounts, Access, EmployeePassword

from .views import CurrentUserView
from .auth_views import ActivityView, CsrfView, LoginView, LogoutView

urlpatterns = [
    path("accounts/", Accounts.as_view(), name="account-list"),
    re_path(r"^accounts/(?P<pk>[0-9]{1,18})/access/$", Access.as_view(), name="account-access"),
    re_path(r"^accounts/(?P<pk>[0-9]{1,18})/password/$", EmployeePassword.as_view(), name="account-password"),
    path("auth/csrf/", CsrfView.as_view(), name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/activity/", ActivityView.as_view(), name="auth-activity"),
    path("me/", CurrentUserView.as_view(), name="current-user"),
]
