from rest_framework import viewsets

from .models import Driver, Trailer, Vehicle
from .permissions import CanReadFleetResources
from .serializers import DriverSerializer, TrailerSerializer, VehicleSerializer


class VehicleViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = VehicleSerializer
    permission_classes = [CanReadFleetResources]
    queryset = Vehicle.objects.order_by("registration_number", "id")


class TrailerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = TrailerSerializer
    permission_classes = [CanReadFleetResources]
    queryset = Trailer.objects.order_by("registration_number", "id")


class DriverViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DriverSerializer
    permission_classes = [CanReadFleetResources]
    queryset = Driver.objects.order_by("full_name", "id")
