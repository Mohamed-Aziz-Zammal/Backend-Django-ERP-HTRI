from rest_framework.routers import SimpleRouter

from .views import (
    InventoryArticleViewSet, InventoryCategoryViewSet, PurchaseReceiptViewSet,
    PurchaseViewSet, StockMovementViewSet, SupplierViewSet, UnitOfMeasureViewSet,
)

router = SimpleRouter()
router.register("articles", InventoryArticleViewSet, basename="article")
router.register("inventory-categories", InventoryCategoryViewSet, basename="inventory-category")
router.register("units", UnitOfMeasureViewSet, basename="unit")
router.register("suppliers", SupplierViewSet, basename="supplier")
router.register("purchases", PurchaseViewSet, basename="purchase")
router.register("receipts", PurchaseReceiptViewSet, basename="receipt")
router.register("stock-movements", StockMovementViewSet, basename="stock-movement")

urlpatterns = router.urls
