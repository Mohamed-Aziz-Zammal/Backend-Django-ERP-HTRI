from rest_framework.routers import SimpleRouter

from .views import TransportOperationViewSet

router = SimpleRouter()
router.register("operations", TransportOperationViewSet, basename="operation")

urlpatterns = router.urls