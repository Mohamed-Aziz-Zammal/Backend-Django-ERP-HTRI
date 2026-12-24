import re

from rest_framework import serializers

from .models import Driver, FuelRefill, RoadTollPayment, Trailer, Vehicle, VehicleOdometerReading


class VehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = ["id", "registration_number", "vehicle_type", "axle_count"]
        read_only_fields = fields


class TrailerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Trailer
        fields = [
            "id", "registration_number", "trailer_type",
            "axle_count_min", "axle_count_max",
            "planned_tires_min", "planned_tires_max", "created_at",
        ]
        read_only_fields = fields


class DriverSerializer(serializers.ModelSerializer):
    class Meta:
        model = Driver
        fields = ["id", "full_name", "phone"]
        read_only_fields = fields


class VehicleOdometerReadingSerializer(serializers.ModelSerializer):
    vehicle_registration = serializers.CharField(source="vehicle.registration_number", read_only=True)
    source_label = serializers.CharField(source="get_source_display", read_only=True)

    class Meta:
        model = VehicleOdometerReading
        fields = [
            "id", "vehicle", "vehicle_registration", "reading_datetime",
            "odometer_km", "source", "source_label", "notes", "created_at",
        ]
        read_only_fields = fields


class FuelRefillSerializer(serializers.ModelSerializer):
    vehicle = serializers.IntegerField(source="odometer_reading.vehicle_id", read_only=True)
    vehicle_registration = serializers.CharField(
        source="odometer_reading.vehicle.registration_number", read_only=True
    )
    reading_datetime = serializers.DateTimeField(source="odometer_reading.reading_datetime", read_only=True)
    odometer_km = serializers.IntegerField(source="odometer_reading.odometer_km", read_only=True)
    driver_name = serializers.CharField(source="driver.full_name", read_only=True, allow_null=True)
    total_cost = serializers.CharField(read_only=True)

    class Meta:
        model = FuelRefill
        fields = [
            "id", "odometer_reading", "vehicle", "vehicle_registration", "reading_datetime",
            "odometer_km", "driver", "driver_name", "liters", "is_full_tank", "unit_price",
            "total_cost", "supplier", "invoice_number", "notes", "created_at",
        ]
        read_only_fields = fields


class RoadTollPaymentSerializer(serializers.ModelSerializer):
    vehicle_registration = serializers.CharField(source="vehicle.registration_number", read_only=True)

    class Meta:
        model = RoadTollPayment
        fields = [
            "id", "vehicle", "vehicle_registration", "payment_date", "amount", "duration_months",
            "valid_from", "valid_until", "reference", "notes", "created_at",
        ]
        read_only_fields = fields


class RoadTollAttentionSerializer(serializers.Serializer):
    vehicle_id = serializers.IntegerField()
    registration_number = serializers.CharField()
    status = serializers.CharField(read_only=True)
    status_label = serializers.CharField()
    last_payment_id = serializers.IntegerField(source="last_payment.pk", allow_null=True)
    valid_until = serializers.DateField(allow_null=True)
    alert_start_date = serializers.DateField(allow_null=True)
    days_remaining = serializers.IntegerField(allow_null=True)


class ReportDateField(serializers.DateField):
    def to_internal_value(self, data):
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", data):
            raise serializers.ValidationError("Format attendu : AAAA-MM-JJ.")
        return super().to_internal_value(data)


class FullTankConsumptionQuerySerializer(serializers.Serializer):
    date_from = ReportDateField(required=False)
    date_to = ReportDateField(required=False)
    vehicle_id = serializers.RegexField(
        r"\A[0-9]+\Z", required=False, trim_whitespace=False, max_length=19
    )

    def validate_vehicle_id(self, value):
        vehicle_id = int(value)
        if not 1 <= vehicle_id <= 2**63 - 1:
            raise serializers.ValidationError("Identifiant de camion hors limites.")
        return vehicle_id


# Keep the exact decimal values returned by the service.
class ConsumptionCycleSerializer(serializers.Serializer):
    start_date = serializers.DateTimeField()
    end_date = serializers.DateTimeField()
    odometer_start = serializers.IntegerField()
    odometer_end = serializers.IntegerField()
    kilometers = serializers.IntegerField()
    refill_count = serializers.IntegerField()
    total_liters = serializers.CharField()
    consumption_l_per_100km = serializers.CharField(allow_null=True)
    status = serializers.CharField(read_only=True)


class VehicleConsumptionSerializer(serializers.Serializer):
    vehicle_id = serializers.IntegerField()
    registration_number = serializers.CharField()
    cycles = ConsumptionCycleSerializer(many=True)


class ConsumptionTotalsSerializer(serializers.Serializer):
    completed_cycles = serializers.IntegerField()
    total_liters = serializers.CharField()
    total_km = serializers.IntegerField()
    average_consumption_l_per_100km = serializers.CharField(allow_null=True)


class FullTankConsumptionReportSerializer(serializers.Serializer):
    date_from = serializers.DateField(allow_null=True)
    date_to = serializers.DateField(allow_null=True)
    vehicles = VehicleConsumptionSerializer(many=True)
    totals = ConsumptionTotalsSerializer()
