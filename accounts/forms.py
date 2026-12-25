from django import forms
from django.contrib.auth.forms import (
    AdminPasswordChangeForm, UserChangeForm, UserCreationForm,
)
from django.contrib.auth.models import Group
from django.db.models import F, Func, Value
from django.db.models.functions import Lower

from core.roles import ALL_ROLES, DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER

from .models import User


ROLE_LABELS = {
    DATA_ENTRY: "Agent de saisie",
    PLANNER: "Planificateur",
    DISPATCHER: "Dispatcher",
    FLEET_MANAGER: "Responsable parc automobile",
}


def is_employee(user):
    return not (user.is_staff or user.is_superuser)


class BusinessRoleField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return ROLE_LABELS[obj.name]


class AccountEmailForm(forms.ModelForm):
    business_roles = BusinessRoleField(
        label="Rôles métier", required=False, widget=forms.CheckboxSelectMultiple,
        queryset=Group.objects.filter(name__in=ALL_ROLES),
    )
    roles_present = forms.CharField(widget=forms.HiddenInput, initial="1", required=False)
    account_status = forms.ChoiceField(
        label="Statut du compte", widget=forms.RadioSelect,
        choices=(("active", "Actif"), ("inactive", "Inactif")),
    )
    email = forms.EmailField(
        label="Adresse électronique",
        max_length=254,
        error_messages={
            "required": "L’adresse électronique est obligatoire.",
            "invalid": "Saisissez une adresse électronique valide.",
        },
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not is_employee(self.instance):
            for name in ("business_roles", "roles_present", "account_status"):
                self.fields.pop(name, None)
            return
        self.initial["account_status"] = "active" if self.instance.is_active else "inactive"
        self.initial["roles_present"] = "1"
        field = self.fields["business_roles"]
        available = {group.name: group for group in field.queryset}
        field.choices = [
            (available[name].pk, field.label_from_instance(available[name]))
            for name in ALL_ROLES if name in available
        ]
        if len(available) != len(ALL_ROLES):
            field.help_text = "Attention, certains rôles métier ne sont pas initialisés."
        self.initial["business_roles"] = [
            group.pk for group in getattr(self.instance, "business_groups", [])
        ]

    def clean(self):
        data = super().clean()
        if not is_employee(self.instance):
            if any(key in self.data for key in ("business_roles", "roles_present", "account_status")):
                raise forms.ValidationError("Les accès de ce compte sont protégés.")
        elif data.get("roles_present") != "1":
            raise forms.ValidationError("Sélection des rôles incomplète. Rechargez la page.")
        return data

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        # Match legacy addresses padded with whitespace, including tabs.
        trimmed = Func(
            F("email"), Value("^[[:space:]\u00a0]+|[[:space:]\u00a0]+$"),
            Value(""), Value("g"), function="REGEXP_REPLACE",
        )
        users = User.objects.alias(normalized_email=Lower(trimmed))
        if users.exclude(pk=self.instance.pk).filter(normalized_email=email).exists():
            raise forms.ValidationError("Cette adresse électronique est déjà utilisée.")
        return email


class AccountCreationForm(AccountEmailForm, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")


class AccountChangeForm(AccountEmailForm, UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = ("first_name", "last_name", "email", "password")


class AccountPasswordForm(AdminPasswordChangeForm):
    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            user.save(update_fields=["password"])
        return user

    def clean(self):
        data = super().clean()
        if not data.get("set_usable_password"):
            raise forms.ValidationError("Un mot de passe utilisable est obligatoire.")
        return data
