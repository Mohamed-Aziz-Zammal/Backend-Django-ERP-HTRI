from django.db.models import Q
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.entry_api import EntryInput
from .driver_services import driver_directory, register_driver, set_driver_active
from .permissions import CanManageDrivers


class DriverInput(EntryInput):
    full_name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=30, allow_blank=True, required=False)


class DriverDirectory(viewsets.GenericViewSet):
    permission_classes = [CanManageDrivers]
    serializer_class = DriverInput
    lookup_value_regex = "[0-9]{1,18}"

    def list(self, request):
        rows = driver_directory()
        term = request.query_params.get("search", "").strip()
        if term:
            rows = rows.filter(Q(full_name__icontains=term) | Q(phone__icontains=term))
        rows = rows.filter(is_active=request.query_params.get("archived") != "1")
        return self.get_paginated_response(self.paginate_queryset(
            rows.values("id", "full_name", "phone", "is_active", "reserved")
        ))

    def create(self, request):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        driver = register_driver(**data.validated_data)
        return Response({"id": driver.pk, **DriverInput(driver).data}, status=201)

    def change_activity(self, request, pk, active):
        self.get_serializer(data=request.data).is_valid(raise_exception=True)
        set_driver_active(pk, active)
        return Response(status=204)

    @action(detail=True, methods=["post"], serializer_class=EntryInput)
    def archive(self, request, pk=None):
        return self.change_activity(request, pk, False)

    @action(detail=True, methods=["post"], serializer_class=EntryInput)
    def reactivate(self, request, pk=None):
        return self.change_activity(request, pk, True)
