from rest_framework import viewsets

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier
from .permissions import CanReadLogistics
from .serializers import (
    BookingContainerSerializer,
    BookingSerializer,
    ContainerMovementSerializer,
    ContainerSerializer,
    DossierSerializer,
)


class DossierViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DossierSerializer
    permission_classes = [CanReadLogistics]
    queryset = Dossier.objects.select_related("customer").order_by("-created_at", "-id")


class BookingViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = BookingSerializer
    permission_classes = [CanReadLogistics]
    queryset = Booking.objects.select_related("dossier__customer").order_by("-created_at", "-id")


class BookingContainerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = BookingContainerSerializer
    permission_classes = [CanReadLogistics]
    queryset = BookingContainer.objects.select_related(
        "booking", "container"
    ).order_by("-assigned_at", "-id")


class ContainerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ContainerSerializer
    permission_classes = [CanReadLogistics]
    queryset = Container.objects.order_by("container_number", "id")


class ContainerMovementViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ContainerMovementSerializer
    permission_classes = [CanReadLogistics]
    queryset = ContainerMovement.objects.select_related(
        "container", "created_by"
    ).order_by("-moved_at", "-id")
