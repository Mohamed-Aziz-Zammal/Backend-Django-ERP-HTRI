from rest_framework.routers import SimpleRouter

from .views import (
    MaintenanceInterventionViewSet, OilChangeViewSet, TireInspectionViewSet,
    TireInstallationViewSet, TireViewSet,
)

router = SimpleRouter()
router.register("maintenance-interventions", MaintenanceInterventionViewSet, basename="maintenance-intervention")
router.register("tires", TireViewSet, basename="tire")
router.register("tire-installations", TireInstallationViewSet, basename="tire-installation")
router.register("tire-inspections", TireInspectionViewSet, basename="tire-inspection")
router.register("oil-changes", OilChangeViewSet, basename="oil-change")

urlpatterns = router.urls
