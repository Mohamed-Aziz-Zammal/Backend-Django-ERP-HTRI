from rest_framework import viewsets

from .models import TransportOperation
from .permissions import CanReadOperations
from .serializers import TransportOperationSerializer


class TransportOperationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = TransportOperationSerializer
    permission_classes = [CanReadOperations]
    queryset = TransportOperation.objects.select_related(
        "booking_container__booking",
        "container",
        "vehicle",
        "trailer",
        "driver",
    ).order_by("-planned_start_at", "-id")