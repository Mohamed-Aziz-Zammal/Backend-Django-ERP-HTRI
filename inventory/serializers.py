from rest_framework import serializers

from .models import (
    InventoryArticle, InventoryCategory, Purchase, PurchaseLine, PurchaseReceipt,
    PurchaseReceiptLine, StockMovement, Supplier, UnitOfMeasure,
)


class UnitOfMeasureSerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitOfMeasure
        fields = ["id", "code", "name", "is_active", "created_at"]
        read_only_fields = fields


class InventoryCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = InventoryCategory
        fields = ["id", "name", "description", "is_active", "created_at"]
        read_only_fields = fields


class InventoryArticleSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    unit_code = serializers.CharField(source="unit.code", read_only=True)
    unit_name = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = InventoryArticle
        fields = [
            "id", "reference", "name", "category", "category_name", "unit", "unit_code",
            "unit_name", "description", "is_active", "created_at",
        ]
        read_only_fields = fields


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = [
            "id", "code", "name", "phone", "email", "address", "tax_identifier",
            "is_active", "created_at",
        ]
        read_only_fields = fields


class PurchaseLineSerializer(serializers.ModelSerializer):
    line_type_label = serializers.CharField(source="get_line_type_display", read_only=True)
    article_reference = serializers.CharField(source="article.reference", read_only=True, allow_null=True)
    article_name = serializers.CharField(source="article.name", read_only=True, allow_null=True)
    vehicle_registration = serializers.CharField(
        source="vehicle.registration_number", read_only=True, allow_null=True
    )
    trailer_registration = serializers.CharField(
        source="trailer.registration_number", read_only=True, allow_null=True
    )
    intervention_reference = serializers.CharField(
        source="intervention.reference", read_only=True, allow_null=True
    )

    class Meta:
        model = PurchaseLine
        fields = [
            "id", "line_type", "line_type_label", "article", "article_reference", "article_name",
            "description", "vehicle", "vehicle_registration", "trailer", "trailer_registration",
            "intervention", "intervention_reference", "quantity", "unit_price", "amount",
            "notes", "created_at",
        ]
        read_only_fields = fields


class PurchaseSerializer(serializers.ModelSerializer):
    supplier_code = serializers.CharField(source="supplier.code", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    lines = PurchaseLineSerializer(many=True, read_only=True)

    class Meta:
        model = Purchase
        fields = [
            "id", "supplier", "supplier_code", "supplier_name", "invoice_number", "invoice_date",
            "status", "status_label", "notes", "created_at", "updated_at", "lines",
        ]
        read_only_fields = fields


class PurchaseReceiptLineSerializer(serializers.ModelSerializer):
    article = serializers.IntegerField(source="purchase_line.article_id", read_only=True, allow_null=True)
    article_reference = serializers.CharField(
        source="purchase_line.article.reference", read_only=True, allow_null=True
    )
    article_name = serializers.CharField(source="purchase_line.article.name", read_only=True, allow_null=True)
    description = serializers.CharField(source="purchase_line.description", read_only=True)

    class Meta:
        model = PurchaseReceiptLine
        fields = [
            "id", "purchase_line", "article", "article_reference", "article_name",
            "description", "quantity_received", "notes", "created_at",
        ]
        read_only_fields = fields


class PurchaseReceiptSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="purchase.invoice_number", read_only=True)
    supplier = serializers.IntegerField(source="purchase.supplier_id", read_only=True)
    supplier_name = serializers.CharField(source="purchase.supplier.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    lines = PurchaseReceiptLineSerializer(many=True, read_only=True)

    class Meta:
        model = PurchaseReceipt
        fields = [
            "id", "purchase", "invoice_number", "supplier", "supplier_name", "receipt_number",
            "receipt_date", "status", "status_label", "notes", "created_at", "updated_at", "lines",
        ]
        read_only_fields = fields


class StockMovementSerializer(serializers.ModelSerializer):
    article_reference = serializers.CharField(source="article.reference", read_only=True)
    article_name = serializers.CharField(source="article.name", read_only=True)
    unit_code = serializers.CharField(source="article.unit.code", read_only=True)
    movement_type_label = serializers.CharField(source="get_movement_type_display", read_only=True)
    receipt = serializers.IntegerField(source="receipt_line.receipt_id", read_only=True, allow_null=True)
    receipt_number = serializers.CharField(
        source="receipt_line.receipt.receipt_number", read_only=True, allow_null=True
    )

    class Meta:
        model = StockMovement
        fields = [
            "id", "article", "article_reference", "article_name", "unit_code", "movement_type",
            "movement_type_label", "quantity", "receipt_line", "receipt", "receipt_number",
            "movement_date", "notes",
        ]
        read_only_fields = fields
