from rest_framework import serializers

from .models import Driver, Trailer, Vehicle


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
