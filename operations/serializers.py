from collections.abc import Mapping

from rest_framework import serializers
from rest_framework.utils.html import is_html_input

from logistics.models import BookingContainer

from .models import TransportOperation
from .services import create_operation


class TransportOperationSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source="get_status_display", read_only=True
    )
    container_number = serializers.CharField(
        source="container.container_number", read_only=True
    )
    # Nullable relations: return null instead of dropping the key
    booking_reference = serializers.CharField(
        source="booking_container.booking.booking_reference",
        read_only=True,
        allow_null=True,
    )
    vehicle_registration = serializers.CharField(
        source="vehicle.registration_number", read_only=True, allow_null=True
    )
    trailer_registration = serializers.CharField(
        source="trailer.registration_number", read_only=True, allow_null=True
    )
    driver_name = serializers.CharField(
        source="driver.full_name", read_only=True, allow_null=True
    )

    class Meta:
        model = TransportOperation
        fields = [
            "id", "bt_number", "status", "status_label", "flow",
            "operation_type", "booking_container", "booking_reference",
            "container", "container_number", "vehicle",
            "vehicle_registration", "trailer", "trailer_registration",
            "driver", "driver_name", "planned_start_at", "planned_end_at",
            "actual_started_at", "actual_ended_at", "departure",
            "destination", "rotations",
        ]


class TransportOperationCreateSerializer(serializers.Serializer):
    booking_container = serializers.PrimaryKeyRelatedField(
        queryset=BookingContainer.objects.select_related("container", "booking"),
        pk_field=serializers.IntegerField(),
    )
    flow = serializers.ChoiceField(choices=TransportOperation.Flow.choices)
    operation_type = serializers.ChoiceField(choices=TransportOperation.OperationType.choices)
    planned_start_at = serializers.DateTimeField()
    departure = serializers.CharField(max_length=255, allow_blank=True, default="")
    destination = serializers.CharField(max_length=255, allow_blank=True, default="")
    rotations = serializers.IntegerField(min_value=1, default=1)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            return super().to_internal_value(data)

        errors = {
            key: ["Ce champ n'est pas autorisé."]
            for key in data if key not in self.fields
        }
        # DRF normally coerces numbers to strings and accepts integral floats.
        for key in ("departure", "destination"):
            if key in data and not isinstance(data[key], str):
                errors[key] = ["Une chaîne de caractères est requise."]
        for key in ("booking_container", "rotations"):
            if key in data and type(data[key]) is not int and not (
                is_html_input(data) and isinstance(data[key], str) and data[key].isdecimal()
            ):
                errors[key] = ["Un entier est requis."]
        if errors:
            raise serializers.ValidationError(errors)
        return super().to_internal_value(data)

    def create(self, validated_data):
        return create_operation(**validated_data)
