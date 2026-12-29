from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.entry_api import EntryViewSet
from customers.serializers import CustomerSerializer

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier
from .permissions import CanReadLogistics
from .services import create_complete_dossier, save_assignment
from .serializers import (
    BookingContainerInput,
    BookingContainerSerializer,
    BookingInput,
    BookingSerializer,
    ContainerMovementSerializer,
    CompleteDossierInput,
    ContainerInput,
    ContainerSerializer,
    DossierInput,
    DossierSerializer,
)


class DossierViewSet(EntryViewSet):
    input_class = DossierInput
    serializer_class = DossierSerializer
    permission_classes = [CanReadLogistics]
    queryset = Dossier.objects.select_related("customer").order_by("-created_at", "-id")

    @action(detail=False, methods=["post"], serializer_class=CompleteDossierInput)
    def complete(self, request):
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        customer, dossier, booking, links = create_complete_dossier(**payload.validated_data)
        return Response({
            "customer": CustomerSerializer(customer).data,
            "dossier": DossierSerializer(dossier).data,
            "booking": BookingSerializer(booking).data,
            "booking_containers": BookingContainerSerializer(links, many=True).data,
        }, status=status.HTTP_201_CREATED)


class BookingViewSet(EntryViewSet):
    input_class = BookingInput
    serializer_class = BookingSerializer
    permission_classes = [CanReadLogistics]
    queryset = Booking.objects.select_related("dossier__customer").order_by("-created_at", "-id")


class BookingContainerViewSet(EntryViewSet):
    persist = staticmethod(save_assignment)
    input_class = BookingContainerInput
    serializer_class = BookingContainerSerializer
    permission_classes = [CanReadLogistics]
    queryset = BookingContainer.objects.select_related(
        "booking", "container"
    ).order_by("-assigned_at", "-id")


class ContainerViewSet(EntryViewSet):
    input_class = ContainerInput
    serializer_class = ContainerSerializer
    permission_classes = [CanReadLogistics]
    queryset = Container.objects.order_by("container_number", "id")


class ContainerMovementViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ContainerMovementSerializer
    permission_classes = [CanReadLogistics]
    queryset = ContainerMovement.objects.select_related(
        "container", "created_by"
    ).order_by("-moved_at", "-id")
