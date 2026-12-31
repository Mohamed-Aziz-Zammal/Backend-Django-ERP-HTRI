from django.urls import path
from rest_framework.routers import SimpleRouter
from .cost_api import Costs, Entry
from .driver_api import DriverDirectory

from .views import (
    DriverViewSet, FuelRefillViewSet, FullTankConsumptionView, RoadTollAttentionView,
    RoadTollPaymentViewSet, TrailerViewSet, VehicleOdometerReadingViewSet, VehicleViewSet,
)

router = SimpleRouter()
router.register("vehicles", VehicleViewSet, basename="vehicle")
router.register("trailers", TrailerViewSet, basename="trailer")
router.register("drivers", DriverViewSet, basename="driver")
router.register("dispatch-drivers", DriverDirectory, basename="dispatch-driver")
router.register("odometer-readings", VehicleOdometerReadingViewSet, basename="odometer-reading")
router.register("fuel-refills", FuelRefillViewSet, basename="fuel-refill")
router.register("road-toll-payments", RoadTollPaymentViewSet, basename="road-toll-payment")

urlpatterns = router.urls + [
    path("fleet-costs/", Costs.as_view(), name="fleet-costs"),
    path("fleet-entries/<slug:kind>/", Entry.as_view(), name="fleet-entry"),
    path("road-toll-attention/", RoadTollAttentionView.as_view(), name="road-toll-attention"),
    path("full-tank-consumption/", FullTankConsumptionView.as_view(), name="full-tank-consumption"),
]
