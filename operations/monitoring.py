"""Read-only booking progress. Never count BTs or use the reusable container's global status."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Case, Count, Exists, F, OuterRef, Prefetch, Q, Sum, Value, When
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.response import Response

from core.roles import DIRECTOR
from logistics.models import BookingContainer, Dossier
from . import execution
from .execution_api import stamp
from .models import DispatchEvent, TransportOperation
from .permissions import CanMonitorDossiers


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


def memberships(row):
    return BookingContainer.objects.filter(booking__dossier=row).select_related(
        "container", "dispatch_item__load", "dispatch_item__operation", "dispatch_item__park_operation"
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
        rows = self.get_queryset()
        if values.get("flow"):
            rows = rows.filter(transport__flow=values["flow"])
        term = values["search"]
        if term:
            # Matching one number must not narrow the counts for its entire booking.
            match = BookingContainer.objects.filter(booking__dossier=OuterRef("pk")).filter(
                Q(container__container_number__icontains=term) | Q(transport_operations__bt_number__icontains=term))
            rows = rows.filter(Q(dossier_reference__icontains=term) | Q(customer__name__icontains=term)
                               | Q(booking__booking_reference__icontains=term) | Exists(match))
        now = timezone.now()
        filters = {key: Q(state=key) for key in ("waiting", "running", "finished")}
        filters.update(open=~Q(state="finished"), park=Q(parked__gt=0),
                       late=Q(transport__flow="EXPORT", transport__vessel_at__lt=now) & ~Q(state="finished"))
        summary = rows.aggregate(
            dossiers=Count("pk"), containers=Sum("total", default=0), delivered=Sum("completed", default=0),
            at_park=Sum("parked", default=0), **{key: Count("pk", filter=q) for key, q in filters.items()}
        )
        summary["remaining"] = summary["containers"] - summary["delivered"]
        if values.get("state"):
            rows = rows.filter(filters[values["state"]])
        commercial = self.commercial()
        response = self.get_paginated_response([overview(row, commercial, now) for row in self.paginate_queryset(rows)])
        response.data.update(summary=summary, as_of=stamp(now))
        return response

    def retrieve(self, request, pk=None):
        row = self.get_object()
        containers = [container_info(link, row.transport) for link in memberships(row)]
        result = overview(row, self.commercial(), timezone.now())
        result.update(containers=containers, distribution=Counter(item["label"] for item in containers),
                      shipping_line=row.transport.shipping_line, empty_return_location=row.transport.empty_return_location)
        return Response(result)
