from rest_framework import serializers

from .models import (
    MaintenanceCostLine, MaintenanceIntervention, OilChange, Tire, TireInspection,
    TireInstallation,
)


class MaintenanceCostLineSerializer(serializers.ModelSerializer):
    cost_type_label = serializers.CharField(source="get_cost_type_display", read_only=True)

    class Meta:
        model = MaintenanceCostLine
        fields = [
            "id", "cost_type", "cost_type_label", "description", "quantity",
            "unit_price", "amount", "notes", "created_at",
        ]
        read_only_fields = fields


class MaintenanceInterventionSerializer(serializers.ModelSerializer):
    vehicle_registration = serializers.CharField(
        source="vehicle.registration_number", read_only=True, allow_null=True
    )
    trailer_registration = serializers.CharField(
        source="trailer.registration_number", read_only=True, allow_null=True
    )
    category_name = serializers.CharField(source="category.name", read_only=True, allow_null=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    cost_lines = MaintenanceCostLineSerializer(many=True, read_only=True)

    class Meta:
        model = MaintenanceIntervention
        fields = [
            "id", "reference", "vehicle", "vehicle_registration", "trailer",
            "trailer_registration", "category", "category_name", "intervention_date",
            "odometer_km", "description", "diagnosis", "supplier", "invoice_number",
            "next_maintenance_date", "next_maintenance_km", "status", "status_label",
            "notes", "created_at", "updated_at", "cost_lines",
        ]
        read_only_fields = fields


class TireSerializer(serializers.ModelSerializer):
    tire_type_name = serializers.CharField(source="tire_type.name", read_only=True)
    max_km = serializers.IntegerField(source="tire_type.max_km", read_only=True, allow_null=True)

    class Meta:
        model = Tire
        fields = [
            "id", "inventory_code", "tire_type", "tire_type_name", "max_km",
            "brand", "model", "serial_number", "manufacture_date", "created_at",
        ]
        read_only_fields = fields


class TireInstallationSerializer(serializers.ModelSerializer):
    tire_inventory_code = serializers.CharField(source="tire.inventory_code", read_only=True)
    vehicle_registration = serializers.CharField(source="vehicle.registration_number", read_only=True)
    position_label = serializers.CharField(source="get_position_display", read_only=True)
    installed_at = serializers.DateTimeField(source="installed_reading.reading_datetime", read_only=True)
    installed_odometer_km = serializers.IntegerField(source="installed_reading.odometer_km", read_only=True)
    removed_at = serializers.DateTimeField(
        source="removed_reading.reading_datetime", read_only=True, allow_null=True
    )
    removed_odometer_km = serializers.IntegerField(
        source="removed_reading.odometer_km", read_only=True, allow_null=True
    )

    class Meta:
        model = TireInstallation
        fields = [
            "id", "tire", "tire_inventory_code", "vehicle", "vehicle_registration",
            "position", "position_label", "installed_reading", "installed_at",
            "installed_odometer_km", "removed_reading", "removed_at", "removed_odometer_km",
            "removal_reason", "notes", "created_at",
        ]
        read_only_fields = fields


class TireInspectionSerializer(serializers.ModelSerializer):
    tire = serializers.IntegerField(source="installation.tire_id", read_only=True)
    tire_inventory_code = serializers.CharField(source="installation.tire.inventory_code", read_only=True)
    vehicle = serializers.IntegerField(source="installation.vehicle_id", read_only=True)
    vehicle_registration = serializers.CharField(
        source="installation.vehicle.registration_number", read_only=True
    )
    position = serializers.CharField(source="installation.position", read_only=True)
    position_label = serializers.CharField(source="installation.get_position_display", read_only=True)
    reading_datetime = serializers.DateTimeField(source="odometer_reading.reading_datetime", read_only=True)
    odometer_km = serializers.IntegerField(source="odometer_reading.odometer_km", read_only=True)
    inspected_by_username = serializers.CharField(source="inspected_by.username", read_only=True)
    result_label = serializers.CharField(source="get_result_display", read_only=True)

    class Meta:
        model = TireInspection
        fields = [
            "id", "installation", "tire", "tire_inventory_code", "vehicle",
            "vehicle_registration", "position", "position_label", "odometer_reading",
            "reading_datetime", "odometer_km", "inspected_by", "inspected_by_username",
            "result", "result_label", "notes", "created_at",
        ]
        read_only_fields = fields


class OilChangeSerializer(serializers.ModelSerializer):
    intervention_reference = serializers.CharField(source="intervention.reference", read_only=True)
    intervention_date = serializers.DateField(source="intervention.intervention_date", read_only=True)
    vehicle_registration = serializers.CharField(source="vehicle.registration_number", read_only=True)
    reading_datetime = serializers.DateTimeField(source="odometer_reading.reading_datetime", read_only=True)
    odometer_km = serializers.IntegerField(source="odometer_reading.odometer_km", read_only=True)

    class Meta:
        model = OilChange
        fields = [
            "id", "intervention", "intervention_reference", "intervention_date",
            "vehicle", "vehicle_registration", "odometer_reading", "reading_datetime",
            "odometer_km", "oil_type", "quantity_liters", "created_at",
        ]
        read_only_fields = fields
