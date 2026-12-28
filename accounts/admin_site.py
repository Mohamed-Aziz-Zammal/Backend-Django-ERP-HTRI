from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import logout
from django.db import transaction
from django.shortcuts import redirect

from .models import User
from .throttling import LoginLimit, limit_source
from .session_http import GENERATION, login_transition, persist_login
from .session_services import _replace_locked_authority, revoke_all_user_sessions, revoke_session_if_current


class LockedAdminForm(AdminAuthenticationForm):
    def clean(self):
        username = self.cleaned_data.get("username")
        candidate = User.objects.select_for_update().filter(username=username).first()
        data = super().clean()
        user = self.get_user()
        if user is not None:
            if candidate is None or candidate.pk != user.pk or getattr(self.request, "_switch_target", user.pk) != user.pk:
                raise self.get_invalid_login_error()
            self.request.admin_authority = _replace_locked_authority(user)
        return data


class ERPAdminSite(AdminSite):
    login_form = LockedAdminForm

    def login(self, request, extra_context=None):
        if request.method != "POST":
            return super().login(request, extra_context)
        limit = LoginLimit(request, "username", request.POST.get("username", "").strip())
        blocked = limit_source(request) or limit.check()
        if blocked:
            return blocked
        with login_transition(request, username=request.POST.get("username", "").strip()):
            previous = request.session.session_key
            response = super().login(request, extra_context)
            authority = getattr(request, "admin_authority", None)
            if authority is None:
                transaction.set_rollback(True)
                if response.status_code == 200:
                    limit.failed()
                return response
            if previous and request.session.session_key == previous:
                request.session.cycle_key()
            return persist_login(request, authority, response)

    @transaction.atomic
    def logout(self, request, extra_context=None):
        uid, generation = request.user.pk, request.session.get(GENERATION)
        response = super().logout(request, extra_context)
        if request.method == "POST" and response.status_code < 400:
            revoke_session_if_current(user_id=uid, generation=generation)
        return response

    def password_change(self, request, extra_context=None):
        if request.method != "POST":
            return super().password_change(request, extra_context)
        with transaction.atomic():
            account = User.objects.select_for_update().get(pk=request.user.pk)
            if account.password != request.user.password or not account.is_active:
                logout(request)
                return redirect("admin:login")
            request.user = account
            response = super().password_change(request, extra_context)
            if response.status_code == 302:
                revoke_all_user_sessions(user_id=account.pk)
                logout(request)
                return redirect("admin:login")
            return response
