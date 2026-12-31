"""Read-only booking progress. Never count BTs or use the reusable container's global status."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Case, Count, Exists, F, Max, OuterRef, Prefetch, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.roles import DIRECTOR
from logistics.models import BookingContainer, Dossier
from . import execution
from .execution_api import stamp
from .models import DispatchEvent, DispatchItem, DispatchLoad, TransportOperation
from .permissions import CanMonitorDossiers, CanReadDirection


LINK = "booking__booking_containers"
ITEM = LINK + "__dispatch_item"
FINISH = {"EXPORT": "DELIVERED", "IMPORT": "RETURNED"}


def progress_rows():
    final = Q()
    for flow, stage in FINISH.items():
        final |= Q(transport__flow=flow, **{ITEM + "__stage": stage})
    started = Q(**{ITEM + "__operation__actual_started_at__isnull": False})
    # Count only the booking memberships. Park legs and event history are loaded separately.
    rows = Dossier.objects.filter(transport__flow__in=FINISH).select_related(
        "transport", "booking", "customer"
    ).annotate(
        total=F("transport__expected_quantity"),
        registered=Count(LINK),
        completed=Count(LINK, filter=final),
        parked=Count(LINK, filter=Q(**{ITEM + "__stage": "PARKED"})),
        started=Count(LINK, filter=started),
    ).annotate(
        state=Case(
            When(total__gt=0, completed=F("total"), registered=F("total"), then=Value("finished")),
            When(Q(started__gt=0) | Q(completed__gt=0) | Q(parked__gt=0), then=Value("running")),
            default=Value("waiting"),
        )
    )
    return rows.order_by("-created_at", "-pk")


class Filters(serializers.Serializer):
    flow = serializers.ChoiceField(choices=list(FINISH), required=False)
    state = serializers.ChoiceField(choices=["waiting", "running", "finished", "open", "park", "late"], required=False)
    search = serializers.CharField(max_length=254, allow_blank=True, default="")


def overview(row, commercial, now):
    details = row.transport
    remaining = max(0, row.total - row.completed)
    ratio = Decimal(row.completed * 100) / row.total if row.total else Decimal(0)
    result = {
        "id": row.pk, "reference": row.dossier_reference, "customer": row.customer.name,
        "booking": row.booking.booking_reference if hasattr(row, "booking") else None,
        "flow": details.flow, "vessel": details.vessel_name, "vessel_at": stamp(details.vessel_at),
        "location": details.customer_location, "state": row.state,
        "total": row.total, "completed": row.completed, "remaining": remaining,
        "unregistered": max(0, row.total - row.registered), "parked": row.parked,
        "percent": str(min(ratio, Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "late": details.flow == "EXPORT" and details.vessel_at < now and row.state != "finished",
    }
    if commercial:
        result.update(total_price=str(details.total_price), phone=details.contact_phone)
    return result


def memberships():
    return BookingContainer.objects.select_related(
        "container", "booking__dossier__transport", "booking__dossier__customer",
        "dispatch_item__load", "dispatch_item__operation", "dispatch_item__park_operation"
    ).prefetch_related(
        Prefetch("transport_operations", queryset=TransportOperation.objects.select_related(
            "driver", "vehicle", "trailer").order_by("pk"), to_attr="trips"),
        Prefetch("dispatch_item__events", queryset=DispatchEvent.objects.select_related(
            "recorded_by", "operation").order_by("pk"), to_attr="timeline"),
    ).order_by("pk")


def container_info(link, details):
    item = getattr(link, "dispatch_item", None)
    appointment = next((op.customer_requested_at for op in link.trips if op.customer_requested_at), None)
    if item and item.load.sent_at and item.operation_id:
        stage = execution.stage(item)
        label = execution.LABELS[stage]
    elif item:
        stage = "APPROVED" if item.approved_at else "VALIDATION"
        label = "Validé · en attente du second conteneur" if item.approved_at else "À valider"
    elif details.flow == "EXPORT" and not appointment:
        stage, label = "COORDINATION", "Rendez-vous à fixer"
    else:
        stage, label = "PLANNING", "À planifier"

    return {
        "id": link.pk, "number": link.container.container_number,
        "load": item.load_id if item else None,
        "type": link.container.container_type or details.container_type,
        "appointment": stamp(appointment), "stage": stage, "label": label,
        "finished": stage == FINISH[details.flow],
        "route": execution.route(item) if item else None, "priority": item.load.priority if item else None,
        "approved_at": stamp(item.approved_at) if item else None,
        "sent_at": stamp(item.load.sent_at) if item else None,
        "parked_at": stamp(item.parked_at) if item else None,
        "exit_at": stamp(item.park_operation.planned_start_at) if item and item.park_operation else None,
        "trips": [{
            "bt": op.bt_number, "status": op.get_status_display(), "start": stamp(op.planned_start_at),
            "started": stamp(op.actual_started_at), "ended": stamp(op.actual_ended_at),
            "driver": op.driver.full_name if op.driver else None,
            "truck": op.vehicle.registration_number if op.vehicle else None,
            "trailer": op.trailer.registration_number if op.trailer else None,
        } for op in link.trips],
        "events": [{
            "id": event.pk, "description": event.description, "at": stamp(event.recorded_at),
            "user": event.recorded_by.username if event.recorded_by else None, "bt": event.operation.bt_number,
        } for event in (item.timeline if item else [])],
    }


class DirectionFilters(serializers.Serializer):
    flow = serializers.ChoiceField(choices=list(FINISH), required=False)
    search = serializers.CharField(max_length=254, allow_blank=True, default="")
    view = serializers.ChoiceField(choices=[
        "dossiers", "open", "waiting", "running", "finished", "late", "soon", "missing",
        "active", "completed", "containers", "ready", "park", "planned", "incoming",
    ], default="dossiers")


def scoped_dossiers(rows, values):
    if values.get("flow"):
        rows = rows.filter(transport__flow=values["flow"])
    term = values["search"]
    if term:
        # Match the dossier without filtering out its other booking memberships.
        match = BookingContainer.objects.filter(booking__dossier=OuterRef("pk")).filter(
            Q(container__container_number__icontains=term) | Q(transport_operations__bt_number__icontains=term))
        rows = rows.filter(Q(dossier_reference__icontains=term) | Q(customer__name__icontains=term)
                           | Q(booking__booking_reference__icontains=term) | Exists(match))
    return rows


def dossier_counts(rows, now):
    filters = {key: Q(state=key) for key in ("waiting", "running", "finished")}
    export_open = Q(transport__flow="EXPORT") & ~Q(state="finished")
    filters.update(open=~Q(state="finished"), park=Q(parked__gt=0),
                   late=export_open & Q(transport__vessel_at__lt=now),
                   soon=export_open & Q(transport__vessel_at__gte=now, transport__vessel_at__lte=now + timedelta(days=1)),
                   missing=Q(registered__lt=F("total")))
    summary = rows.aggregate(
        dossiers=Count("pk"), containers=Sum("total", default=0), delivered=Sum("completed", default=0),
        registered_count=Sum("registered", default=0), at_park=Sum("parked", default=0),
        **{key: Count("pk", filter=q) for key, q in filters.items()}
    )
    summary["remaining"] = summary["containers"] - summary["delivered"]
    return summary, filters


def activity(rows, view, summary, filters):
    ids = rows.order_by().values("pk")
    items = execution.sent_items().filter(booking_container__booking__dossier_id__in=ids)
    buckets = execution.park_filters()
    buckets["ready"] = Q(operation__status="PLANNED") | Q(park_operation__status="PLANNED")
    summary.update(items.aggregate(**{key: Count("pk", filter=q) for key, q in buckets.items()}))
    # A group may span bookings. Always check every partner before marking it complete.
    loads = DispatchLoad.objects.filter(pk__in=items.order_by().values("load_id")).annotate(
        pending=Count("items", filter=~Q(items__stage__in=execution.FINAL)),
        ended=Max(Coalesce("items__park_operation__actual_ended_at", "items__operation__actual_ended_at")),
    )
    summary.update(loads.aggregate(active=Count("pk", filter=Q(pending__gt=0)),
                                   completed=Count("pk", filter=Q(pending=0))))
    if view in ("active", "completed"):
        loads = loads.prefetch_related(Prefetch("items", queryset=DispatchItem.objects.only(
            "load_id", "booking_container_id").order_by("pk")))
        if view == "completed":
            loads = loads.filter(pending=0).order_by("-ended", "-pk")
        else:
            loads = loads.filter(pending__gt=0).order_by("priority", "pk")
        return "journeys", loads
    if view in buckets:
        items = items.filter(buckets[view])
        if view == "park":
            items = items.order_by("parked_at", "pk")
        return "items", items
    if view == "containers":
        return "containers", memberships().filter(booking__dossier_id__in=ids).order_by("-booking__dossier_id", "pk")
    if view in filters:
        rows = rows.filter(filters[view])
    return "dossiers", rows.order_by(Case(When(state="finished", then=1), default=0), "transport__vessel_at", "pk")


def activity_line(link):
    dossier = link.booking.dossier
    return {
        **container_info(link, dossier.transport), "dossier": dossier.pk, "reference": dossier.dossier_reference,
        "booking": link.booking.booking_reference, "customer": dossier.customer.name,
        "location": dossier.transport.customer_location, "flow": dossier.transport.flow,
        "vessel_at": stamp(dossier.transport.vessel_at),
    }


class MonitoringViewSet(viewsets.GenericViewSet):
    permission_classes = [CanMonitorDossiers]
    queryset = progress_rows()
    lookup_value_regex = "[0-9]{1,18}"

    def commercial(self):
        user = self.request.user
        return user.is_superuser or user.groups.filter(name=DIRECTOR).exists()

    def list(self, request):
        params = Filters(data=request.query_params)
        params.is_valid(raise_exception=True)
        values = params.validated_data
        rows = scoped_dossiers(self.get_queryset(), values)
        now = timezone.now()
        summary, filters = dossier_counts(rows, now)
        if values.get("state"):
            rows = rows.filter(filters[values["state"]])
        commercial = self.commercial()
        response = self.get_paginated_response([overview(row, commercial, now) for row in self.paginate_queryset(rows)])
        response.data.update(summary=summary, as_of=stamp(now))
        return response

    @action(detail=False, methods=["get"], permission_classes=[CanReadDirection])
    def direction(self, request):
        params = DirectionFilters(data=request.query_params)
        params.is_valid(raise_exception=True)
        values = params.validated_data
        now = timezone.now()
        rows = scoped_dossiers(self.get_queryset(), values)
        summary, filters = dossier_counts(rows, now)
        kind, queryset = activity(rows, values["view"], summary, filters)
        page = self.paginate_queryset(queryset)
        if kind == "dossiers":
            data = [overview(row, True, now) for row in page]
        elif kind == "containers":
            data = [activity_line(link) for link in page]
        else:
            groups = [list(row.items.all()) if kind == "journeys" else [row] for row in page]
            links = {link.pk: link for link in memberships().filter(
                pk__in=[item.booking_container_id for group in groups for item in group])}
            data = [{"id": row.pk, "items": [activity_line(links[item.booking_container_id]) for item in group]}
                    for row, group in zip(page, groups)]
        response = self.get_paginated_response(data)
        response.data.update(summary=summary, as_of=stamp(now), kind=kind)
        return response

    def retrieve(self, request, pk=None):
        row = self.get_object()
        containers = [container_info(link, row.transport) for link in memberships().filter(booking__dossier=row)]
        result = overview(row, self.commercial(), timezone.now())
        if self.commercial():
            result["customer_instructions"] = row.transport.customer_instructions
        result.update(containers=containers, distribution=Counter(item["label"] for item in containers),
                      shipping_line=row.transport.shipping_line, empty_return_location=row.transport.empty_return_location)
        return Response(result)
