from django.urls import path

from .views import CurrentUserView
from .auth_views import ActivityView, CsrfView, LoginView, LogoutView

urlpatterns = [
    path("auth/csrf/", CsrfView.as_view(), name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/activity/", ActivityView.as_view(), name="auth-activity"),
    path("me/", CurrentUserView.as_view(), name="current-user"),
]
