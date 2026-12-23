from rest_framework import serializers

from .models import TransportOperation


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