"""Customer delivery appointments for export bookings."""
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.db.models.functions import Replace, Upper
from django.db.models import Value
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.entry_api import EntryInput
from core.entry_services import entry_transaction, save_entry
from logistics.models import Booking, BookingContainer, Container
from .models import OperationHistory, TransportOperation
from .permissions import CanCoordinateExports, CanCreateOperations
from .services import create_operation


class AppointmentInput(EntryInput):
    container_numbers = serializers.ListField(child=serializers.CharField(max_length=20), allow_empty=False)
    requested_at = serializers.DateTimeField()
    original_at = serializers.DateTimeField(required=False)

    def validate_container_numbers(self, values):
        numbers = ["".join(value.upper().split()) for value in values]
        if len(set(numbers)) != len(numbers):
            raise serializers.ValidationError("Un numéro figure plusieurs fois dans ce rendez-vous.")
        return numbers


def save_appointments(booking_id, user, container_numbers, requested_at, original_at=None):
    with entry_transaction():
        # Unlike corrections, later batches are allowed after the first BT.
        booking = Booking.objects.select_for_update(of=("self",)).select_related(
            "dossier__transport"
        ).filter(pk=booking_id, dossier__transport__flow="EXPORT").first()
        if not booking:
            raise ValidationError("Booking export introuvable.")
        details = booking.dossier.transport
        links = {link.container_id: link for link in BookingContainer.objects.select_for_update()
                 .filter(booking=booking).order_by("pk")}
        for number in sorted(container_numbers):
            rows = list(Container.objects.select_for_update().annotate(
                normalized=Upper(Replace("container_number", Value(" "), Value("")))
            ).filter(normalized=number)[:2])
            if len(rows) > 1:
                raise ValidationError(f"{number} : plusieurs conteneurs correspondent à ce numéro.")
            container = rows[0] if rows else save_entry(Container(), {
                "container_number": number, "container_type": details.container_type,
            })
            link = links.get(container.pk)
            if not link:
                if len(links) >= details.expected_quantity:
                    raise ValidationError("La quantité prévue du booking est dépassée.")
                link = save_entry(BookingContainer(), {"booking": booking, "container": container})
                links[container.pk] = link
            operations = TransportOperation.objects.select_for_update().filter(booking_container=link)
            trip = operations.filter(customer_requested_at__isnull=False).first()
            if trip:
                if trip.customer_requested_at == requested_at:
                    continue
                if hasattr(trip, "dispatch_item"):
                    raise ValidationError(f"{number} : voyage déjà pris en charge par la planification.")
                if trip.status != "PLANNED" or trip.customer_requested_at != original_at:
                    raise ValidationError(f"{number} : rendez-vous déjà enregistré ou modifié. Actualisez la fiche.")
                trip.customer_requested_at = trip.planned_start_at = requested_at
                trip.full_clean()
                trip.save(update_fields=["customer_requested_at", "planned_start_at", "updated_at"])
                OperationHistory.objects.create(
                    operation=trip, changed_by=user, previous_status=trip.status, new_status=trip.status,
                    notes=f"Rendez-vous client : {original_at.isoformat()} → {requested_at.isoformat()}",
                )
                continue
            if original_at is not None or operations.exists():
                raise ValidationError(f"{number} : vérifiez les opérations existantes avant de planifier.")
            if TransportOperation.objects.filter(
                container=container, customer_requested_at__isnull=False,
                status__in=["PLANNED", "ASSIGNED", "IN_PROGRESS"],
            ).exists():
                raise ValidationError(f"{number} : déjà planifié dans un autre booking.")
            create_operation(
                booking_container=link, flow="EXPORT", operation_type="DELIVERY",
                changed_by=user, destination=details.customer_location,
                planned_start_at=requested_at, customer_requested_at=requested_at,
            )


class ExportBookingSerializer(serializers.ModelSerializer):
    dossier_reference = serializers.CharField(source="dossier.dossier_reference")
    customer = serializers.CharField(source="dossier.customer.name")
    phone = serializers.CharField(source="dossier.transport.contact_phone")
    location = serializers.CharField(source="dossier.transport.customer_location")
    vessel = serializers.CharField(source="dossier.transport.vessel_name")
    vessel_at = serializers.DateTimeField(source="dossier.transport.vessel_at")
    container_type = serializers.CharField(source="dossier.transport.container_type")
    total = serializers.IntegerField(source="dossier.transport.expected_quantity")
    scheduled = serializers.IntegerField()
    remaining = serializers.SerializerMethodField()

    def get_remaining(self, obj):
        return obj.dossier.transport.expected_quantity - obj.scheduled

    class Meta:
        model = Booking
        fields = ("id", "booking_reference", "dossier_reference", "customer", "phone", "location",
                  "vessel", "vessel_at", "container_type", "total", "scheduled", "remaining")


class TripSerializer(serializers.ModelSerializer):
    in_planning = serializers.BooleanField(source="dispatch_item.pk", default=False)
    container_number = serializers.CharField(source="container.container_number")
    booking_reference = serializers.CharField(source="booking_container.booking.booking_reference")
    customer = serializers.CharField(source="booking_container.booking.dossier.customer.name")

    class Meta:
        model = TransportOperation
        fields = ("id", "bt_number", "container_number", "customer_requested_at", "status", "in_planning",
                  "booking_reference", "customer", "destination")


def scheduled_trips():
    return TransportOperation.objects.filter(customer_requested_at__isnull=False).select_related(
        "container", "booking_container__booking__dossier__customer", "dispatch_item"
    ).order_by("customer_requested_at", "pk")


class ExportBookingViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ExportBookingSerializer
    permission_classes = [CanCoordinateExports]
    queryset = Booking.objects.filter(dossier__transport__flow="EXPORT").select_related(
        "dossier__transport", "dossier__customer"
    ).annotate(scheduled=Count(
        "booking_containers__transport_operations",
        filter=Q(booking_containers__transport_operations__customer_requested_at__isnull=False),
    )).order_by("-created_at", "-pk")

    def get_queryset(self):
        rows = super().get_queryset()
        term = self.request.query_params.get("search", "").strip()
        if term:
            rows = rows.filter(Q(booking_reference__icontains=term) | Q(dossier__customer__name__icontains=term)
                               | Q(dossier__dossier_reference__icontains=term))
        return rows

    def retrieve(self, request, *args, **kwargs):
        booking = self.get_object()
        trips = scheduled_trips().filter(booking_container__booking=booking)
        return Response({**ExportBookingSerializer(booking).data, "trips": TripSerializer(trips, many=True).data})

    @action(detail=True, methods=["post"], serializer_class=AppointmentInput)
    def appointments(self, request, pk=None):
        booking = self.get_object()
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        save_appointments(booking.pk, request.user, **payload.validated_data)
        return self.retrieve(request)


class ExportPlanningViewSet(viewsets.GenericViewSet):
    serializer_class = TripSerializer
    permission_classes = [CanCreateOperations]
    queryset = scheduled_trips().filter(status="PLANNED", dispatch_item__isnull=True)

    def list(self, request):
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(self.get_serializer(page, many=True).data)
