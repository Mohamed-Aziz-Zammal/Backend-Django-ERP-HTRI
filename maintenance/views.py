from rest_framework import viewsets

from .models import MaintenanceIntervention, OilChange, Tire, TireInspection, TireInstallation
from .permissions import CanReadMaintenance
from .serializers import (
    MaintenanceInterventionSerializer, OilChangeSerializer, TireInspectionSerializer,
    TireInstallationSerializer, TireSerializer,
)


class MaintenanceInterventionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = MaintenanceInterventionSerializer
    permission_classes = [CanReadMaintenance]
    queryset = (
        MaintenanceIntervention.objects.select_related("vehicle", "trailer", "category")
        .prefetch_related("cost_lines")
        .order_by("-intervention_date", "-created_at", "-id")
    )


class TireViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = TireSerializer
    permission_classes = [CanReadMaintenance]
    queryset = Tire.objects.select_related("tire_type").order_by("inventory_code", "id")


class TireInstallationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = TireInstallationSerializer
    permission_classes = [CanReadMaintenance]
    queryset = TireInstallation.objects.select_related(
        "tire", "vehicle", "installed_reading", "removed_reading"
    ).order_by("-installed_reading__reading_datetime", "-id")


class TireInspectionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = TireInspectionSerializer
    permission_classes = [CanReadMaintenance]
    queryset = TireInspection.objects.select_related(
        "installation__tire", "installation__vehicle", "odometer_reading", "inspected_by"
    ).order_by("-odometer_reading__reading_datetime", "-id")


class OilChangeViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OilChangeSerializer
    permission_classes = [CanReadMaintenance]
    queryset = OilChange.objects.select_related(
        "intervention", "vehicle", "odometer_reading"
    ).order_by("-odometer_reading__reading_datetime", "-id")
