from decimal import Decimal

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from core.entry_api import EntryInput
from fleet.models import Driver, Trailer, Vehicle
from . import execution as service
from .models import DispatchLoad
from .permissions import CanManagePark, CanReadBonuses, CanReceiveLoads
from .planning_api import describe


class Window(EntryInput):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()


class Assignment(Window):
    operation_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    driver = serializers.PrimaryKeyRelatedField(queryset=Driver.objects.all())
    vehicle = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all())
    trailer = serializers.PrimaryKeyRelatedField(queryset=Trailer.objects.all())


class Advance(EntryInput):
    expected = serializers.ChoiceField(choices=list(service.LABELS))


class Route(EntryInput):
    destination = serializers.ChoiceField(choices=DispatchLoad.Route.choices)


class Exit(EntryInput):
    departure = serializers.DateTimeField()


class Bonus(EntryInput):
    operation_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    date = serializers.DateField()
    reason = serializers.CharField(max_length=200)
    amount = serializers.DecimalField(max_digits=12, decimal_places=3, min_value=Decimal("0.001"))
    request_id = serializers.UUIDField()


class Week(EntryInput):
    day = serializers.DateField()


def stamp(value):
    return serializers.DateTimeField().to_representation(value) if value else None


def trip_data(op):
    return {
        "id": op.pk, "bt": op.bt_number, "status": op.status, "start": stamp(op.planned_start_at),
        "end": stamp(op.planned_end_at), "driver": op.driver.full_name if op.driver else None,
        "phone": op.driver.phone if op.driver else None,
        "truck": op.vehicle.registration_number if op.vehicle else None,
        "trailer": op.trailer.registration_number if op.trailer else None,
        "started": stamp(op.actual_started_at), "ended": stamp(op.actual_ended_at),
    }


class ItemOutput(serializers.Serializer):
    def to_representation(self, item):
        op = service.current(item)
        link = item.booking_container
        details = link.booking.dossier.transport
        step = service.stage(item)
        following = service.next_stage(item)
        parked = step == "PARKED"
        full = (step not in ("UNLOADED", "RETURNING", "RETURNED")
                if details.flow == "IMPORT" else step in ("LOADED", "TO_PARK", "PARKED", "TO_PORT", "DELIVERED"))
        now = timezone.now()
        return {
            **describe(link, item.operation.customer_requested_at or details.vessel_at, op.bt_number),
            "id": item.pk, "load": item.load_id, "priority": item.load.priority,
            "grouped": item.group_size == 2 and not item.park_operation_id,
            "route": service.route(item), "can_reroute": service.can_reroute(item),
            "stage": step, "label": service.LABELS[step], "full": full,
            "next": following, "next_label": service.LABELS.get(following),
            "parked_at": stamp(item.parked_at), "exit_at": stamp(item.park_operation.planned_start_at)
            if item.park_operation_id else None,
            "park_minutes": int((now - item.parked_at).total_seconds() // 60) if parked else None,
            "vessel_minutes": int((details.vessel_at - now).total_seconds() // 60) if details.flow == "EXPORT" else None,
            "return_location": details.empty_return_location, "shipping_line": details.shipping_line,
            "current": trip_data(op), "previous": trip_data(item.operation) if item.park_operation_id else None,
        }


class ExecutionViewSet(viewsets.GenericViewSet):
    permission_classes = [CanReceiveLoads]
    serializer_class = ItemOutput
    lookup_value_regex = "[0-9]{1,18}"
    queryset = service.sent_items().annotate(group_size=Count("load__items"))

    def list(self, request):
        rows = self.get_queryset()
        tab = request.query_params.get("tab", "active")
        waiting = Q(operation__status="PLANNED") | Q(park_operation__status="PLANNED")
        filters = {
            "active": ~Q(stage__in=service.FINAL), "waiting": waiting,
            "park": Q(stage="PARKED"), "finished": Q(stage__in=service.FINAL),
            "client": Q(stage="TO_CLIENT"), "onsite": Q(stage__in=["AT_CLIENT", "LOADING", "LOADED", "UNLOADING", "UNLOADED"]),
            "port": Q(stage="TO_PORT"), "delivered": Q(stage="DELIVERED"),
        }
        if tab not in filters:
            raise ValidationError("Filtre inconnu.")
        counts = service.sent_items().aggregate(**{key: Count("pk", filter=query) for key, query in filters.items()})
        return self.page(rows.filter(filters[tab]), counts)

    def page(self, rows, counts):
        term = self.request.query_params.get("search", "").strip()
        if term:
            rows = rows.filter(Q(booking_container__container__container_number__icontains=term) |
                               Q(booking_container__booking__booking_reference__icontains=term) |
                               Q(booking_container__booking__dossier__customer__name__icontains=term) |
                               Q(operation__bt_number__icontains=term) | Q(park_operation__bt_number__icontains=term))
        page = self.paginate_queryset(rows)
        response = self.get_paginated_response(ItemOutput(page, many=True).data)
        response.data["counts"] = counts
        return response

    @action(detail=False, methods=["get"], permission_classes=[CanManagePark])
    def park(self, request):
        return self.page(self.get_queryset().filter(stage="PARKED").order_by("parked_at", "pk"), {})

    def retrieve(self, request, pk=None):
        item = self.get_object()
        events = item.events.select_related("operation", "recorded_by").order_by("pk")
        return Response({**ItemOutput(item).data, "events": [
            {"id": event.pk, "at": stamp(event.recorded_at), "description": event.description,
             "bt": event.operation.bt_number, "user": event.recorded_by.username if event.recorded_by else None}
            for event in events
        ]})

    def validate_input(self, values):
        payload = self.get_serializer(data=values)
        payload.is_valid(raise_exception=True)
        return payload.validated_data

    @action(detail=False, methods=["get"], serializer_class=Window)
    def availability(self, request):
        return Response(service.availability(**self.validate_input(request.query_params)))

    @action(detail=False, methods=["get"], serializer_class=Week, permission_classes=[CanReadBonuses])
    def weekly(self, request):
        return Response(service.weekly_report(**self.validate_input(request.query_params)))

    def apply_action(self, handler):
        handler(int(self.kwargs["pk"]), self.request.user, **self.validate_input(self.request.data))
        return Response(status=204)

    @action(detail=True, methods=["post"], serializer_class=Assignment)
    def assign(self, request, pk=None):
        return self.apply_action(service.assign)

    @action(detail=True, methods=["post"], serializer_class=Advance)
    def advance(self, request, pk=None):
        return self.apply_action(service.advance)

    @action(detail=True, methods=["post"], serializer_class=Route)
    def reroute(self, request, pk=None):
        return self.apply_action(service.reroute)

    @action(detail=True, methods=["post"], serializer_class=Exit, permission_classes=[CanManagePark])
    def departure(self, request, pk=None):
        return self.apply_action(service.schedule_exit)

    @action(detail=True, methods=["post"], serializer_class=Bonus)
    def bonus(self, request, pk=None):
        return self.apply_action(service.record_bonus)
