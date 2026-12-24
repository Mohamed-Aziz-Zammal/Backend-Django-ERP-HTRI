from rest_framework.routers import SimpleRouter

from .views import (
    BookingContainerViewSet,
    BookingViewSet,
    ContainerMovementViewSet,
    ContainerViewSet,
    DossierViewSet,
)

router = SimpleRouter()
router.register("dossiers", DossierViewSet, basename="dossier")
router.register("bookings", BookingViewSet, basename="booking")
router.register("booking-containers", BookingContainerViewSet, basename="booking-container")
router.register("containers", ContainerViewSet, basename="container")
router.register("container-movements", ContainerMovementViewSet, basename="container-movement")

urlpatterns = router.urls
