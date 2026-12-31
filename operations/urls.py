from rest_framework.routers import SimpleRouter

from .views import TransportOperationViewSet
from .monitoring import MonitoringViewSet
from .execution_api import ExecutionViewSet
from .planning_api import DispatchInboxViewSet, PlanningViewSet
from .coordination import ExportBookingViewSet, ExportPlanningViewSet

router = SimpleRouter()
router.register("dossier-monitoring", MonitoringViewSet, basename="dossier-monitoring")
router.register("dispatch", ExecutionViewSet, basename="dispatch")
router.register("planning", PlanningViewSet, basename="planning")
router.register("dispatch-inbox", DispatchInboxViewSet, basename="dispatch-inbox")
router.register("export-bookings", ExportBookingViewSet, basename="export-booking")
router.register("export-planning", ExportPlanningViewSet, basename="export-planning")
router.register("operations", TransportOperationViewSet, basename="operation")

urlpatterns = router.urls
