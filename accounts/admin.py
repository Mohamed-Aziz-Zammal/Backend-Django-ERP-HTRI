from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth import logout
from django.db import transaction
from django.shortcuts import redirect
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import Prefetch

from core.roles import ALL_ROLES

from .email import USER_EMAIL_ERROR_MESSAGES
from .forms import (
    ROLE_LABELS, AccountChangeForm, AccountCreationForm, AccountPasswordForm, is_employee,
)
from .models import User
from .session_services import revoke_all_user_sessions


admin.site.unregister(Group)


class RoleFilter(admin.SimpleListFilter):
    title = "Rôle métier"
    parameter_name = "role"

    def lookups(self, request, model_admin):
        return [(name, ROLE_LABELS[name]) for name in ALL_ROLES]

    def queryset(self, request, queryset):
        if self.value() in ALL_ROLES:
            return queryset.filter(groups__name=self.value())
        return queryset


@admin.register(User)
class AccountAdmin(UserAdmin):
    @transaction.atomic
    def user_change_password(self, request, id, form_url=""):
        response = super().user_change_password(request, id, form_url)
        if request.method == "POST" and response.status_code == 302:
            target = int(unquote(id))
            revoke_all_user_sessions(user_id=target)
            if request.user.pk == target:
                logout(request)
                return redirect("admin:login")
        return response

    add_form = AccountCreationForm
    form = AccountChangeForm
    change_password_form = AccountPasswordForm
    list_display = (
        "username", "first_name", "last_name", "email", "is_active",
        "role_names", "is_staff", "is_superuser", "last_login", "date_joined",
    )
    list_filter = (RoleFilter, "is_active", "is_staff", "is_superuser")
    search_fields = ("username", "email", "first_name", "last_name")
    ordering = ("username",)
    actions = None
    filter_horizontal = ()
    add_fieldsets = (
        ("Identité", {"fields": ("username", "first_name", "last_name", "email")}),
        ("Mot de passe", {"fields": ("password1", "password2")}),
    )
    fieldsets = (
        ("Identité", {"fields": ("username", "first_name", "last_name", "email")}),
        ("Sécurité", {"fields": ("password",)}),
        ("Historique", {"fields": ("last_login", "date_joined")}),
    )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except IntegrityError as error:
            diag = getattr(error.__cause__, "diag", None)
            if not (
                request.method == "POST"
                and getattr(diag, "sqlstate", None) == "23505"
                and diag.table_name == User._meta.db_table
                and diag.constraint_name == "accounts_user_email_uniq"
            ):
                raise
        # Django has rolled back its atomic block. Force an invalid bound
        # form even if the competing account disappears before redisplay.
        request.account_email_conflict = True
        return super().changeform_view(request, object_id, form_url, extra_context)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if not getattr(request, "account_email_conflict", False):
            return form

        class ConflictForm(form):
            def clean_email(self):
                raise ValidationError(USER_EMAIL_ERROR_MESSAGES["unique"], code="unique")

        return ConflictForm

    def get_queryset(self, request):
        users = super().get_queryset(request)
        # The admin change form runs inside atomic(), before form validation.
        if request.method == "POST" and request.resolver_match.url_name == "accounts_user_change":
            users = users.select_for_update()
        return users.prefetch_related(Prefetch(
            "groups", queryset=Group.objects.filter(name__in=ALL_ROLES),
            to_attr="business_groups",
        ))

    @admin.display(description="Rôles métier")
    def role_names(self, obj):
        names = {group.name for group in obj.business_groups}
        return ", ".join(ROLE_LABELS[name] for name in ALL_ROLES if name in names) or "Aucun rôle métier"

    def get_fieldsets(self, request, obj=None):
        fields = ("business_roles", "roles_present", "account_status")
        if obj and not is_employee(obj):
            fields = ("role_names", "is_active")
        return super().get_fieldsets(request, obj) + (("Accès ERP", {"fields": fields}),)

    def get_readonly_fields(self, request, obj=None):
        if not obj:
            return ()
        fields = ("username", "last_login", "date_joined")
        return fields if is_employee(obj) else fields + ("role_names", "is_active")

    def save_model(self, request, obj, form, change):
        if is_employee(obj):
            obj.is_active = form.cleaned_data["account_status"] == "active"
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        user = form.instance
        if not is_employee(user):
            return
        current = set(user.business_groups) if change else set()
        requested = set(form.cleaned_data["business_roles"])
        if current - requested:
            user.groups.remove(*(current - requested))
        if requested - current:
            user.groups.add(*(requested - current))

    def has_change_permission(self, request, obj=None):
        user = request.user
        return (
            user.is_authenticated and user.is_active
            and user.is_staff and user.is_superuser
        )

    has_view_permission = has_change_permission
    has_add_permission = has_change_permission
    has_module_permission = has_change_permission

    def has_delete_permission(self, request, obj=None):
        return False
