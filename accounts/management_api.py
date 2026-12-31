"""Administration of employee accounts and connection-time reporting."""
from datetime import date, datetime, timedelta

from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.db.models.functions import Coalesce, Greatest, Least
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from core.roles import ALL_ROLES
from .forms import AccountCreationForm, ROLE_LABELS, is_employee
from .models import ConnectionPeriod, User
from .session_services import (
    ABSOLUTE_SESSION_LIFETIME, SESSION_INACTIVITY_TIMEOUT, change_account_password, evaluate_session_expiration,
)


class AccountAdministrator(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return user.is_authenticated and user.is_active and user.is_staff and user.is_superuser


def usage(now, month):
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        first = date.fromisoformat(month + "-01")
        if first.year == 9999 or first.isoformat()[:7] != month:
            raise ValueError
    except ValueError:
        raise serializers.ValidationError({"month": "Mois invalide (AAAA-MM)."})
    start = timezone.make_aware(datetime(first.year, first.month, 1))
    end = start.replace(year=start.year + (start.month == 12), month=start.month % 12 + 1)
    periods = ConnectionPeriod.objects.annotate(
        activity=Coalesce("final_activity_at", "user__session_state__last_activity_at"),
        stop=Least(Coalesce("closed_at", now), now, F("started_at") + ABSOLUTE_SESSION_LIFETIME,
                   F("activity") + SESSION_INACTIVITY_TIMEOUT),
    )
    intervals = periods.values("user_id").annotate(
        total=Sum(Greatest(F("stop") - F("started_at"), timedelta(0))),
        today=Sum(Greatest(F("stop") - Greatest("started_at", today), timedelta(0))),
        month=Sum(Greatest(Least("stop", end) - Greatest("started_at", start), timedelta(0))),
    )
    return {row["user_id"]: {key: int(row[key].total_seconds()) for key in ("total", "today", "month")}
            for row in intervals}


def role_groups(names):
    if not isinstance(names, list) or any(name not in ALL_ROLES for name in names):
        raise serializers.ValidationError({"roles": "Sélection des rôles invalide."})
    groups = list(Group.objects.filter(name__in=names))
    if len(groups) != len(set(names)):
        raise serializers.ValidationError({"roles": "Un rôle demandé est indisponible."})
    return groups


@method_decorator(never_cache, name="dispatch")
@method_decorator(sensitive_post_parameters("password1", "password2"), name="dispatch")
class Accounts(APIView):
    permission_classes = [AccountAdministrator]

    def get(self, request):
        now = timezone.now()
        month = request.query_params.get("month", timezone.localdate(now).strftime("%Y-%m"))
        times = usage(now, month)
        roles = {g.name: ROLE_LABELS[g.name] for g in Group.objects.filter(name__in=ALL_ROLES)}
        users = User.objects.select_related("session_state").prefetch_related("groups").order_by("username")
        results = []
        for user in users:
            state = getattr(user, "session_state", None)
            online = bool(user.is_active and state and evaluate_session_expiration(
                authenticated_at=state.authenticated_at, last_activity_at=state.last_activity_at, now=now,
            ).is_valid)
            results.append(dict(
                id=user.pk, username=user.username, full_name=user.get_full_name(), email=user.email,
                active=user.is_active, editable=is_employee(user), online=online,
                roles=[g.name for g in user.groups.all() if g.name in roles],
                last_login=user.last_login, seconds=times.get(user.pk, dict(total=0, today=0, month=0)),
            ))
        return Response(dict(month=month, as_of=now, roles=roles, results=results))

    def post(self, request):
        allowed = {"username", "first_name", "last_name", "email", "password1", "password2", "roles"}
        data = request.data
        if not isinstance(data, dict) or set(data) - allowed or any(
            not isinstance(data.get(k, ""), str) for k in allowed - {"roles"}
        ):
            raise serializers.ValidationError("Champs de création invalides.")
        groups = role_groups(data.get("roles"))
        form = AccountCreationForm(data={**data, "business_roles": [g.pk for g in groups],
                                         "roles_present": "1", "account_status": "active"})
        if not form.is_valid():
            raise serializers.ValidationError({key: list(errors) for key, errors in form.errors.items()})
        try:
            with transaction.atomic():
                employee = form.save()
                employee.groups.add(*groups)
        except IntegrityError:
            raise serializers.ValidationError("Identifiant ou adresse électronique déjà utilisé.")
        return Response({"id": employee.pk}, status=201)


def locked_employee(request, pk):
    employee = get_object_or_404(User.objects.select_for_update(), pk=pk)
    if not is_employee(employee) or employee.pk == request.user.pk:
        raise PermissionDenied("Ce compte est protégé.")
    return employee


@method_decorator(never_cache, name="dispatch")
@method_decorator(sensitive_post_parameters("password1", "password2"), name="dispatch")
class EmployeePassword(APIView):
    permission_classes = [AccountAdministrator]

    @transaction.atomic
    def post(self, request, pk):
        employee = locked_employee(request, pk)
        data = request.data
        if not isinstance(data, dict) or set(data) != {"password1", "password2"} or any(
            not isinstance(value, str) or not value.strip() for value in data.values()
        ):
            raise serializers.ValidationError("Saisissez et confirmez le nouveau mot de passe.")
        if data["password1"] != data["password2"]:
            raise serializers.ValidationError({"password2": "Les mots de passe ne correspondent pas."})
        change_account_password(user_id=employee.pk, password=data["password1"])
        return Response(status=204)


@method_decorator(never_cache, name="dispatch")
class Access(APIView):
    permission_classes = [AccountAdministrator]

    @transaction.atomic
    def post(self, request, pk):
        employee = locked_employee(request, pk)
        data = request.data
        if isinstance(data, dict) and set(data) == {"active"} and type(data["active"]) is bool:
            # The deactivation trigger also revokes the shared session authority.
            employee.is_active = data["active"]
            employee.save(update_fields=["is_active"])
        elif isinstance(data, dict) and set(data) == {"roles"}:
            groups = role_groups(data["roles"])
            existing = set(employee.groups.filter(name__in=ALL_ROLES))
            employee.groups.remove(*(existing - set(groups)))
            employee.groups.add(*(set(groups) - existing))
        else:
            raise serializers.ValidationError("Modifiez les rôles ou le statut du compte.")
        return Response({"id": employee.pk, "active": employee.is_active})
