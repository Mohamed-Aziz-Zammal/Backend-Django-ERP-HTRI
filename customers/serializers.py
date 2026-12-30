from rest_framework import serializers

from core.entry_api import EntryInput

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


class CustomerInput(EntryInput):
    name = serializers.CharField(max_length=200)
    code = serializers.CharField(max_length=50, allow_blank=True, allow_null=True, default=None)
    phone = serializers.CharField(max_length=30, allow_blank=True, default="")
    email = serializers.EmailField(max_length=254, allow_blank=True, default="")
    address = serializers.CharField(allow_blank=True, default="")

    def validate_code(self, value):
        return value or None


class CustomerSnapshot(EntryInput):
    name = serializers.CharField(trim_whitespace=False)
    code = serializers.CharField(allow_blank=True, allow_null=True, trim_whitespace=False)
    phone = serializers.CharField(allow_blank=True, trim_whitespace=False)
    email = serializers.CharField(allow_blank=True, trim_whitespace=False)
    address = serializers.CharField(allow_blank=True, trim_whitespace=False)


class CustomerUpdateInput(CustomerInput):
    original = CustomerSnapshot(required=False)

    def validate(self, attrs):
        original = attrs.pop("original", None)
        # The entry view holds the customer lock during validation.
        if original and any(getattr(self.instance, key) != value for key, value in original.items()):
            raise serializers.ValidationError("Ce client a été modifié. Actualisez la fiche avant de réessayer.")
        return attrs
