from rest_framework import serializers

from core.entry_api import EntryInput
from customers.models import Customer
from customers.serializers import CustomerInput

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier


class DossierSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = Dossier
        fields = ["id", "dossier_reference", "customer", "customer_name", "created_at"]
        read_only_fields = fields


class BookingSerializer(serializers.ModelSerializer):
    dossier_reference = serializers.CharField(source="dossier.dossier_reference", read_only=True)
    customer = serializers.IntegerField(source="dossier.customer_id", read_only=True)
    customer_name = serializers.CharField(source="dossier.customer.name", read_only=True)

    class Meta:
        model = Booking
        fields = [
            "id", "booking_reference", "dossier", "dossier_reference",
            "customer", "customer_name", "created_at",
        ]
        read_only_fields = fields


class BookingContainerSerializer(serializers.ModelSerializer):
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
            "seal_number", "assigned_at",
        ]
        read_only_fields = fields


class ContainerSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Container
        fields = [
            "id", "container_number", "container_type", "status", "status_label",
            "status_updated_at", "created_at",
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
    containers = ContainerLineInput(many=True, allow_empty=False)

    def validate(self, attrs):
        if ("customer_id" in attrs) == ("customer" in attrs):
            raise serializers.ValidationError("Choisissez un client existant ou indiquez un nouveau client.")
        return attrs
