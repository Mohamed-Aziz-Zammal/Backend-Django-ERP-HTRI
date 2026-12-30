from django.db.models import Count, Exists, OuterRef, Q, Value
from django.db.models.functions import Replace
from rest_framework.exceptions import ValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.entry_api import CanWriteEntry, EntryViewSet
from core.entry_services import entry_transaction
from customers.permissions import CanReadCustomers
from operations.models import TransportOperation
from customers.serializers import CustomerSerializer

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier
from .permissions import CanReadLogistics
from .services import (
    correct_dossier, create_complete_dossier, lock_booking, save_assignment,
    save_booking, save_container, save_dossier,
)
from .serializers import (
    BookingContainerInput,
    BookingContainerSerializer,
    BookingInput,
    BookingSerializer,
    ContainerMovementSerializer,
    CompleteDossierInput,
    ContainerInput,
    ContainerSerializer,
    CorrectionInput,
    DossierInput,
    DossierSerializer,
)


def search_term(request):
    term = request.query_params.get("search", "").strip()
    if len(term) > 254 or "\x00" in term:
        raise ValidationError({"search": "Recherche invalide (254 caractères maximum)."})
    return term


class ReferenceViewSet(EntryViewSet):
    def get_queryset(self):
        rows = super().get_queryset()
        dossier = rows.model is Dossier
        key = "booking_container__booking_id"
        if dossier:
            key = "booking_container__booking__dossier_id"
        rows = rows.annotate(is_locked=Exists(TransportOperation.objects.filter(**{key: OuterRef("pk")})))
        if self.action != "list":
            return rows
        term = search_term(self.request)
        if not term:
            return rows
        parent = "" if dossier else "dossier__"
        child = "booking__" if dossier else ""
        fields = [
            parent + "dossier_reference", parent + "customer__name", child + "booking_reference",
            child + "booking_containers__container__container_number",
            child + "booking_containers__seal_number",
        ]
        if CanReadCustomers().has_permission(self.request, self):
            fields.append(parent + "customer__code")
        match = Q()
        for field in fields:
            match |= Q(**{field + "__icontains": term})
        return rows.filter(match).distinct()


class DossierViewSet(ReferenceViewSet):
    persist = staticmethod(save_dossier)
    input_class = DossierInput
    serializer_class = DossierSerializer
    permission_classes = [CanReadLogistics]
    queryset = Dossier.objects.select_related("customer", "booking", "transport").order_by("-created_at", "-id")

    @action(detail=True, methods=["put"], serializer_class=CorrectionInput,
            permission_classes=[CanWriteEntry])
    def corrections(self, request, pk=None):
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        with entry_transaction():
            dossier = self.get_object()
            correct_dossier(dossier, **payload.validated_data)
            return Response(DossierSerializer(self.get_object(), context=self.get_serializer_context()).data)

    @action(detail=False, methods=["post"], serializer_class=CompleteDossierInput)
    def complete(self, request):
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        customer, dossier, booking, links = create_complete_dossier(**payload.validated_data)
        return Response({
            "customer": CustomerSerializer(customer).data,
            "dossier": DossierSerializer(dossier, context=self.get_serializer_context()).data,
            "booking": BookingSerializer(booking).data,
            "booking_containers": BookingContainerSerializer(links, many=True).data,
        }, status=status.HTTP_201_CREATED)


class BookingViewSet(ReferenceViewSet):
    persist = staticmethod(save_booking)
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
        "booking__dossier__customer", "container"
    ).order_by("-assigned_at", "-id")

    def get_queryset(self):
        if self.action in ("update", "destroy"):
            # The service locks all siblings in PK order and checks membership
            # again. Grabbing one link first could deadlock a container edit.
            return self.queryset.all()
        rows = super().get_queryset()
        if self.action == "list":
            for field in ("booking", "container"):
                value = self.request.query_params.get(field)
                if value is None:
                    continue
                if not value.isdecimal() or len(value) > 19 or not 0 < int(value) < 2**63:
                    raise ValidationError({field: "Identifiant invalide."})
                rows = rows.filter(**{field + "_id": int(value)})
        return rows

    def perform_destroy(self, instance):
        links = lock_booking(instance.booking_id)
        if instance.pk not in links:
            raise ValidationError("Cette affectation n’existe plus.")
        super().perform_destroy(links[instance.pk])


class ContainerViewSet(EntryViewSet):
    persist = staticmethod(save_container)

    def get_queryset(self):
        if self.action == "update":
            return self.queryset.select_for_update(no_key=True)
        rows = super().get_queryset()
        if self.action not in ("list", "retrieve"):
            return rows
        rows = rows.annotate(booking_count=Count("booking_history"))
        term = search_term(self.request) if self.action == "list" else ""
        if not term:
            return rows

        # Keep the count independent of the matching assignment(s).
        match = (Q(booking__booking_reference__icontains=term)
                 | Q(booking__dossier__dossier_reference__icontains=term)
                 | Q(booking__dossier__customer__name__icontains=term)
                 | Q(seal_number__icontains=term))
        if CanReadCustomers().has_permission(self.request, self):
            match |= Q(booking__dossier__customer__code__icontains=term)
        links = BookingContainer.objects.filter(match, container_id=OuterRef("pk"))
        number = term.replace(" ", "").replace("-", "")
        number_match = Q(container_number__icontains=term)
        if number:
            rows = rows.alias(compact_number=Replace(
                Replace("container_number", Value(" "), Value("")), Value("-"), Value("")
            ))
            number_match |= Q(compact_number__icontains=number)
        return rows.filter(number_match | Exists(links))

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
