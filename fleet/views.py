from rest_framework import generics, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Driver, FuelRefill, RoadTollPayment, Trailer, Vehicle, VehicleOdometerReading
from .permissions import CanReadFleetMonitoring, CanReadFleetResources
from .serializers import (
    DriverSerializer, FuelRefillSerializer, FullTankConsumptionQuerySerializer,
    FullTankConsumptionReportSerializer, RoadTollAttentionSerializer,
    RoadTollPaymentSerializer, TrailerSerializer, VehicleOdometerReadingSerializer,
    VehicleSerializer,
)
from .services import get_full_tank_consumption_report, get_road_toll_attention_list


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


class VehicleOdometerReadingViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = VehicleOdometerReadingSerializer
    permission_classes = [CanReadFleetMonitoring]
    queryset = VehicleOdometerReading.objects.select_related("vehicle").order_by(
        "-reading_datetime", "-id"
    )


class FuelRefillViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = FuelRefillSerializer
    permission_classes = [CanReadFleetMonitoring]
    queryset = FuelRefill.objects.select_related("odometer_reading__vehicle", "driver").order_by(
        "-odometer_reading__reading_datetime", "-id"
    )


class RoadTollPaymentViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = RoadTollPaymentSerializer
    permission_classes = [CanReadFleetMonitoring]
    queryset = RoadTollPayment.objects.select_related("vehicle").order_by("-payment_date", "-id")


class RoadTollAttentionView(generics.ListAPIView):
    serializer_class = RoadTollAttentionSerializer
    permission_classes = [CanReadFleetMonitoring]

    def get_queryset(self):
        return get_road_toll_attention_list()


class FullTankConsumptionView(APIView):
    permission_classes = [CanReadFleetMonitoring]

    def get(self, request):
        # A plain dict keeps empty values distinct from omitted optional filters.
        query = FullTankConsumptionQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        try:
            report = get_full_tank_consumption_report(**query.validated_data)
        except ValueError as exc:
            raise ValidationError({"non_field_errors": [str(exc)]}) from exc
        return Response(FullTankConsumptionReportSerializer(report).data)
