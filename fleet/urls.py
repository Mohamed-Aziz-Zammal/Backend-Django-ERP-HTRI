from rest_framework.routers import SimpleRouter

from .views import DriverViewSet, TrailerViewSet, VehicleViewSet

router = SimpleRouter()
router.register("vehicles", VehicleViewSet, basename="vehicle")
router.register("trailers", TrailerViewSet, basename="trailer")
router.register("drivers", DriverViewSet, basename="driver")

urlpatterns = router.urls
