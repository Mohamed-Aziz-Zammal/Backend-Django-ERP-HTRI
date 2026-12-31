from rest_framework import serializers

from django.utils.functional import cached_property
from core.entry_api import CanWriteEntry, EntryInput
from customers.models import Customer
from customers.serializers import CustomerInput

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier, DossierTransport


class TransportInput(EntryInput):
    flow = serializers.ChoiceField(choices=DossierTransport.Flow.choices)
    total_price = serializers.DecimalField(max_digits=15, decimal_places=3, min_value=0)
    contact_phone = serializers.CharField(max_length=30)
    customer_location = serializers.CharField(max_length=255)
    vessel_at = serializers.DateTimeField()
    vessel_name = serializers.CharField(max_length=100, required=False)
    expected_quantity = serializers.IntegerField(min_value=1, max_value=2147483647, required=False)
    container_type = serializers.CharField(max_length=30, required=False)
    shipping_line = serializers.CharField(max_length=100)
    customer_instructions = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    empty_return_location = serializers.CharField(max_length=255, required=False)

    def validate(self, attrs):
        export = {"vessel_name", "expected_quantity", "container_type"}
        inbound = {"empty_return_location"}
        required, excluded = (export, inbound) if attrs["flow"] == "EXPORT" else (inbound, export)
        if attrs["flow"] == "IMPORT":
            excluded = excluded | {"customer_instructions"}
        errors = {key: "Ce champ est obligatoire." for key in required - attrs.keys()}
        errors.update({key: "Ce champ ne concerne pas ce flux." for key in excluded & attrs.keys()})
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class LockSerializer(serializers.ModelSerializer):
    is_locked = serializers.SerializerMethodField()

    def get_is_locked(self, obj):
        if hasattr(obj, "is_locked"):
            return obj.is_locked
        from operations.models import TransportOperation

        booking = obj if isinstance(obj, Booking) else getattr(obj, "booking", None)
        return bool(booking and TransportOperation.objects.filter(booking_container__booking=booking).exists())


class DossierSerializer(LockSerializer):
    @cached_property
    def can_read_commercial(self):
        request = self.context.get("request")
        return request and CanWriteEntry().has_permission(request, None)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        transport = getattr(instance, "transport", None)
        if transport:
            details = TransportInput(transport).data
            if not self.can_read_commercial:
                details.pop("total_price")
                details.pop("contact_phone")
            details["next_step"] = "COORDINATION" if transport.flow == "EXPORT" else "PLANNING"
            data["transport"] = details
        return data

    booking = serializers.IntegerField(source="booking.pk", read_only=True, allow_null=True)
    booking_reference = serializers.CharField(source="booking.booking_reference", read_only=True, allow_null=True)
    booking_created_at = serializers.DateTimeField(source="booking.created_at", read_only=True, allow_null=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = Dossier
        fields = ["id", "dossier_reference", "customer", "customer_name", "created_at",
                  "booking", "booking_reference", "booking_created_at", "is_locked"]
        read_only_fields = fields


class BookingSerializer(LockSerializer):
    dossier_created_at = serializers.DateTimeField(source="dossier.created_at", read_only=True)
    dossier_reference = serializers.CharField(source="dossier.dossier_reference", read_only=True)
    customer = serializers.IntegerField(source="dossier.customer_id", read_only=True)
    customer_name = serializers.CharField(source="dossier.customer.name", read_only=True)

    class Meta:
        model = Booking
        fields = [
            "id", "booking_reference", "dossier", "dossier_reference",
            "customer", "customer_name", "created_at", "dossier_created_at", "is_locked",
        ]
        read_only_fields = fields


class BookingContainerSerializer(serializers.ModelSerializer):
    dossier = serializers.IntegerField(source="booking.dossier_id", read_only=True)
    dossier_reference = serializers.CharField(source="booking.dossier.dossier_reference", read_only=True)
    customer = serializers.IntegerField(source="booking.dossier.customer_id", read_only=True)
    customer_name = serializers.CharField(source="booking.dossier.customer.name", read_only=True)
    booking_reference = serializers.CharField(source="booking.booking_reference", read_only=True)
    container_number = serializers.CharField(source="container.container_number", read_only=True)
    container_type = serializers.CharField(source="container.container_type", read_only=True)
    container_status = serializers.CharField(source="container.status", read_only=True)
    container_status_label = serializers.CharField(
        source="container.get_status_display", read_only=True
    )

    class Meta:
        model = BookingContainer
        fields = [
            "id", "booking", "booking_reference", "container", "container_number",
            "container_type", "container_status", "container_status_label",
            "seal_number", "assigned_at", "dossier", "dossier_reference", "customer", "customer_name",
        ]
        read_only_fields = fields


class ContainerSerializer(serializers.ModelSerializer):
    booking_count = serializers.SerializerMethodField()

    def get_booking_count(self, obj):
        if hasattr(obj, "booking_count"):
            return obj.booking_count
        return obj.booking_history.count()

    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Container
        fields = [
            "id", "container_number", "container_type", "status", "status_label",
            "status_updated_at", "created_at", "booking_count",
        ]
        read_only_fields = fields


class ContainerMovementSerializer(serializers.ModelSerializer):
    container_number = serializers.CharField(source="container.container_number", read_only=True)
    previous_status_label = serializers.CharField(
        source="get_previous_status_display", read_only=True
    )
    new_status_label = serializers.CharField(source="get_new_status_display", read_only=True)
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True, allow_null=True
    )

    class Meta:
        model = ContainerMovement
        fields = [
            "id", "container", "container_number", "previous_status",
            "previous_status_label", "new_status", "new_status_label",
            "moved_at", "created_by", "created_by_username", "notes",
        ]
        read_only_fields = fields


class ReferenceSnapshot(EntryInput):
    dossier_reference = serializers.CharField(max_length=100, trim_whitespace=False)
    booking_reference = serializers.CharField(max_length=100, allow_null=True, trim_whitespace=False)


class SealInput(EntryInput):
    original = serializers.CharField(max_length=100, allow_blank=True, required=False, trim_whitespace=False)
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    seal_number = serializers.CharField(max_length=100, allow_blank=True)


class CorrectionInput(EntryInput):
    original = ReferenceSnapshot(required=False)
    dossier_reference = serializers.CharField(max_length=100)
    booking_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, allow_null=True)
    booking_reference = serializers.CharField(max_length=100, required=False)
    seals = SealInput(many=True)


class DossierInput(EntryInput):
    dossier_reference = serializers.CharField(max_length=100)
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all())


class BookingInput(EntryInput):
    booking_reference = serializers.CharField(max_length=100)
    dossier = serializers.PrimaryKeyRelatedField(queryset=Dossier.objects.all())


class ContainerInput(EntryInput):
    container_number = serializers.CharField(max_length=20)
    container_type = serializers.CharField(max_length=30, allow_blank=True, default="")


class BookingContainerInput(EntryInput):
    booking = serializers.PrimaryKeyRelatedField(queryset=Booking.objects.all())
    container = serializers.PrimaryKeyRelatedField(queryset=Container.objects.all())
    seal_number = serializers.CharField(max_length=100, allow_blank=True, default="")


class ContainerLineInput(EntryInput):
    container_id = serializers.PrimaryKeyRelatedField(queryset=Container.objects.all(), required=False)
    container = ContainerInput(required=False)
    seal_number = serializers.CharField(max_length=100, allow_blank=True, default="")

    def validate(self, attrs):
        if ("container_id" in attrs) == ("container" in attrs):
            raise serializers.ValidationError("Choisissez un conteneur existant ou indiquez un nouveau conteneur.")
        return attrs


class CompleteDossierInput(EntryInput):
    customer_id = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all(), required=False)
    customer = CustomerInput(required=False)
    dossier_reference = serializers.CharField(max_length=100)
    booking_reference = serializers.CharField(max_length=100)
    transport = TransportInput(required=False)
    containers = ContainerLineInput(many=True)

    def validate(self, attrs):
        if ("customer_id" in attrs) == ("customer" in attrs):
            raise serializers.ValidationError("Choisissez un client existant ou indiquez un nouveau client.")
        return attrs
