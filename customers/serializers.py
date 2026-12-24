from rest_framework import serializers

from .models import Customer


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = [
            "id",
            "name",
            "code",
            "phone",
            "email",
            "address",
            "created_at",
        ]
        read_only_fields = fields
