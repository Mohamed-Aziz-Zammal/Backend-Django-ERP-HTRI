from django.db.models import Q
from rest_framework import mixins, status, viewsets
from rest_framework.response import Response

from .models import TransportOperation
from .permissions import CanCreateOperations, CanReadOperations
from .serializers import TransportOperationCreateSerializer, TransportOperationSerializer


class TransportOperationViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = TransportOperationSerializer
    permission_classes = [CanReadOperations]
    queryset = TransportOperation.objects.select_related(
        "booking_container__booking",
        "container",
        "vehicle",
        "trailer",
        "driver",
    ).order_by("-planned_start_at", "-id")

    def get_queryset(self):
        rows = super().get_queryset()
        if not CanCreateOperations().has_permission(self.request, self):
            return rows.filter(Q(customer_requested_at__isnull=True) | Q(dispatch_item__load__sent_at__isnull=False))
        return rows

    def get_permissions(self):
        if self.action == "create":
            return [CanCreateOperations()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == "create":
            return TransportOperationCreateSerializer
        return super().get_serializer_class()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        operation = serializer.save(changed_by=request.user)
        response = TransportOperationSerializer(operation, context=self.get_serializer_context())
        return Response(response.data, status=status.HTTP_201_CREATED)
