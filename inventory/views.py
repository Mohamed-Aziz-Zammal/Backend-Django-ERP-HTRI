from django.db.models import Prefetch
from rest_framework import viewsets

from .models import (
    InventoryArticle, InventoryCategory, Purchase, PurchaseLine, PurchaseReceipt,
    PurchaseReceiptLine, StockMovement, Supplier, UnitOfMeasure,
)
from .permissions import CanReadInventory
from .serializers import (
    InventoryArticleSerializer, InventoryCategorySerializer, PurchaseReceiptSerializer,
    PurchaseSerializer, StockMovementSerializer, SupplierSerializer, UnitOfMeasureSerializer,
)


class InventoryArticleViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = InventoryArticleSerializer
    permission_classes = [CanReadInventory]
    queryset = InventoryArticle.objects.select_related("category", "unit").order_by("name", "id")


class InventoryCategoryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = InventoryCategorySerializer
    permission_classes = [CanReadInventory]
    queryset = InventoryCategory.objects.order_by("name", "id")


class UnitOfMeasureViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = UnitOfMeasureSerializer
    permission_classes = [CanReadInventory]
    queryset = UnitOfMeasure.objects.order_by("name", "id")


class SupplierViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SupplierSerializer
    permission_classes = [CanReadInventory]
    queryset = Supplier.objects.order_by("name", "id")


class PurchaseViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PurchaseSerializer
    permission_classes = [CanReadInventory]
    queryset = (
        Purchase.objects.select_related("supplier")
        .prefetch_related(Prefetch(
            "lines",
            queryset=PurchaseLine.objects.select_related(
                "article", "vehicle", "trailer", "intervention"
            ).order_by("id"),
        ))
        .order_by("-invoice_date", "-created_at", "-id")
    )


class PurchaseReceiptViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PurchaseReceiptSerializer
    permission_classes = [CanReadInventory]
    queryset = (
        PurchaseReceipt.objects.select_related("purchase__supplier")
        .prefetch_related(Prefetch(
            "lines",
            queryset=PurchaseReceiptLine.objects.select_related("purchase_line__article").order_by("id"),
        ))
        .order_by("-receipt_date", "-created_at", "-id")
    )


class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = StockMovementSerializer
    permission_classes = [CanReadInventory]
    queryset = StockMovement.objects.select_related(
        "article__unit", "receipt_line__receipt"
    ).order_by("-movement_date", "-id")
