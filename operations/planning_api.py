from django.db.models import F, OuterRef, Prefetch, Q
from django.db.models.functions import Coalesce
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.entry_api import EntryInput
from .models import DispatchItem, DispatchLoad
from .permissions import CanCreateOperations, CanReceiveLoads
from .planning import (
    approve_container, change_priority, eligible_links, is_twenty, prepare_load, release_draft, size_label,
)


class Selection(EntryInput):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    appointment = serializers.DateTimeField()


class Priority(EntryInput):
    priority = serializers.IntegerField(min_value=1, max_value=2147483647)


class Preparation(Priority):
    route = serializers.ChoiceField(choices=DispatchLoad.Route.choices)
    selections = Selection(many=True, allow_empty=False, max_length=2)


class Approval(EntryInput):
    item_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


def describe(link, appointment, bt):
    dossier = link.booking.dossier
    transport = dossier.transport
    return {
        "id": link.pk, "flow": transport.flow, "container_number": link.container.container_number,
        "container_type": size_label(link), "can_pair": is_twenty(link),
        "booking_reference": link.booking.booking_reference, "dossier_reference": dossier.dossier_reference,
        "customer": dossier.customer.name, "destination": transport.customer_location,
        "vessel_at": serializers.DateTimeField().to_representation(transport.vessel_at),
        "appointment": serializers.DateTimeField().to_representation(appointment), "bt_number": bt,
    }


class CandidateSerializer(serializers.Serializer):
    def to_representation(self, link):
        return describe(link, link.appointment, link.bt)


class LoadSerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = DispatchLoad
        fields = ("id", "priority", "route", "sent_at", "items")

    def get_items(self, load):
        result = []
        for item in load.items.all():
            link = item.booking_container
            op = item.operation
            appointment = (op and op.customer_requested_at) or link.booking.dossier.transport.vessel_at
            result.append({
                **describe(link, appointment, op.bt_number if op else None),
                "item_id": item.pk, "approved": item.approved_at is not None,
            })
        return result


def load_items():
    return DispatchItem.objects.select_related(
        "booking_container__booking__dossier__transport", "booking_container__booking__dossier__customer",
        "booking_container__container", "operation",
    ).order_by("pk")


def loads():
    return DispatchLoad.objects.prefetch_related(Prefetch("items", queryset=load_items()))


class PlanningViewSet(viewsets.GenericViewSet):
    permission_classes = [CanCreateOperations]
    serializer_class = LoadSerializer
    queryset = loads()
    lookup_value_regex = "[0-9]{1,18}"

    def list(self, request):
        rows = self.get_queryset().filter(sent_at__isnull=request.query_params.get("sent") != "1")
        return self.get_paginated_response(LoadSerializer(self.paginate_queryset(rows), many=True).data)

    @action(detail=False, methods=["get"], serializer_class=CandidateSerializer)
    def candidates(self, request):
        rows = eligible_links().annotate(
            appointment=Coalesce("transport_operations__customer_requested_at", "booking__dossier__transport__vessel_at"),
            bt=F("transport_operations__bt_number"),
        ).order_by("appointment", "pk")
        term = request.query_params.get("search", "").strip()
        if term:
            rows = rows.filter(Q(container__container_number__icontains=term) |
                               Q(booking__booking_reference__icontains=term) |
                               Q(booking__dossier__customer__name__icontains=term))
        return self.get_paginated_response(CandidateSerializer(self.paginate_queryset(rows), many=True).data)

    def payload(self, request):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        return data.validated_data

    def create(self, request):
        body = Preparation(data=request.data)
        body.is_valid(raise_exception=True)
        load = prepare_load(**body.validated_data)
        return Response(LoadSerializer(load).data, status=201)

    @action(detail=True, methods=["post"], serializer_class=Priority)
    def priority(self, request, pk=None):
        return Response(LoadSerializer(change_priority(pk, **self.payload(request))).data)

    @action(detail=True, methods=["post"], serializer_class=Approval)
    def approve(self, request, pk=None):
        return Response(LoadSerializer(approve_container(pk, user=request.user, **self.payload(request))).data)

    @action(detail=True, methods=["post"], serializer_class=EntryInput)
    def reset(self, request, pk=None):
        self.payload(request)
        release_draft(pk)
        return Response(status=204)


class DispatchInboxViewSet(viewsets.GenericViewSet):
    permission_classes = [CanReceiveLoads]
    serializer_class = LoadSerializer
    first = DispatchItem.objects.filter(load_id=OuterRef("load_id")).order_by("pk").values("pk")[:1]
    queryset = load_items().select_related("load", "park_operation").filter(
        Q(operation__status="PLANNED", pk=first) | Q(park_operation__status="PLANNED"),
        load__sent_at__isnull=False,
    ).prefetch_related(Prefetch("load__items", queryset=load_items())).order_by("load__priority", "load_id", "pk")

    def list(self, request):
        rows = []
        for item in self.paginate_queryset(self.get_queryset()):
            row = self.get_serializer(item.load).data
            row["route"] = item.route_override or item.load.route
            if item.park_operation_id:
                # After unloading, each container can leave the park on its own BT.
                trip = item.park_operation
                line = describe(item.booking_container, trip.planned_start_at, trip.bt_number)
                row["items"] = [{**line, "destination": trip.destination, "item_id": item.pk, "approved": True}]
                row["park_exit"] = True
            rows.append(row)
        return self.get_paginated_response(rows)
