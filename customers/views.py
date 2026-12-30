import re

from django.db.models import CharField, Func, Q, Value
from rest_framework.exceptions import ValidationError

from core.entry_api import EntryViewSet

from .models import Customer
from .permissions import CanReadCustomers
from .serializers import CustomerInput, CustomerSerializer, CustomerUpdateInput


class CustomerViewSet(EntryViewSet):
    input_class = CustomerInput
    serializer_class = CustomerSerializer
    permission_classes = [CanReadCustomers]
    queryset = Customer.objects.order_by("name", "id")

    def get_serializer_class(self):
        if self.action == "update":
            return CustomerUpdateInput
        return super().get_serializer_class()

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action != "list":
            return queryset
        term = self.request.query_params.get("search", "").strip()
        if not term:
            return queryset
        if len(term) > 254 or "\x00" in term:
            raise ValidationError({"search": ["Recherche invalide (254 caractères maximum)."]})

        match = (
            Q(name__icontains=term) | Q(code__icontains=term)
            | Q(phone__icontains=term) | Q(email__icontains=term)
        )
        # Match a phone fragment even when display separators differ.
        digits = re.sub(r"[^0-9]", "", term)
        if digits and re.fullmatch(r"[0-9+().\s-]+", term):
            queryset = queryset.alias(phone_digits=Func(
                "phone", Value("[^0-9]"), Value(""), Value("g"),
                function="REGEXP_REPLACE", output_field=CharField(),
            ))
            match |= Q(phone_digits__contains=digits)
        return queryset.filter(match)
