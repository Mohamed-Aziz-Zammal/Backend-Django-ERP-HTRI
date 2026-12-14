
from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from .services import confirm_purchase_receipt , validate_purchase

from .models import (
    UnitOfMeasure,
    InventoryCategory,
    InventoryArticle,
    Supplier,
    Purchase,
    PurchaseLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    StockMovement,
)
@admin.register(UnitOfMeasure)
class UnitOfMeasureAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "is_active")
    list_filter = ("is_active",)
    search_fields = ("code", "name")
    ordering = ("name",)



@admin.register(InventoryCategory)
class InventoryCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    ordering = ("name",)


@admin.register(InventoryArticle)
class InventoryArticleAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "name",
        "category",
        "unit",
        "is_active",
    )
    list_filter = ("category", "unit", "is_active")
    search_fields = ("reference", "name", "description")
    ordering = ("name",)
    list_per_page = 25



@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "name",
        "phone",
        "email",
        "is_active",
    )
    list_filter = ("is_active",)
    search_fields = (
        "code",
        "name",
        "phone",
        "email",
        "tax_identifier",
    )
    ordering = ("name",)
    list_per_page = 25



class PurchaseLineInline(admin.TabularInline):
    model = PurchaseLine
    extra = 1
    fields = (
        "line_type",
        "article",
        "description",
        "vehicle",
        "trailer",
        "intervention",
        "quantity",
        "unit_price",
        "amount",
        "notes",
    )

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.status != Purchase.Status.DRAFT:
            return self.fields
        return ()

    def has_add_permission(self, request, obj=None):
        if obj and obj.status != Purchase.Status.DRAFT:
            return False
        return super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj and obj.status != Purchase.Status.DRAFT:
            return False
        return super().has_delete_permission(request, obj)






@admin.register(Purchase)
class PurchaseAdmin(admin.ModelAdmin):
    inlines = [PurchaseLineInline]

    list_display = (
        "invoice_number",
        "supplier",
        "invoice_date",
        "status",
        "created_at",
    )

    list_filter = ("status", "invoice_date", "supplier")
    search_fields = (
        "invoice_number",
        "supplier__name",
        "notes",
    )

    ordering = ("-invoice_date", "-created_at")
    list_per_page = 25

    actions = ["validate_selected_purchases"]

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.status != Purchase.Status.DRAFT:
            return (
                "supplier",
                "invoice_number",
                "invoice_date",
                "status",
                "notes",
            )
        return ("status",)

    def has_delete_permission(self, request, obj=None):
        if obj and obj.status != Purchase.Status.DRAFT:
            return False
        return super().has_delete_permission(request, obj)

    @admin.action(description="Valider les factures sélectionnées")
    def validate_selected_purchases(self, request, queryset):
        success_count = 0
        error_count = 0

        for purchase in queryset:
            try:
                validate_purchase(purchase.pk)
                success_count += 1

            except (ValidationError, Purchase.DoesNotExist) as error:
                error_count += 1
                self.message_user(
                    request,
                    f"Facture {purchase.invoice_number} : {error}",
                    level=messages.ERROR,
                )

        if success_count:
            self.message_user(
                request,
                f"{success_count} facture(s) validée(s) avec succès.",
                level=messages.SUCCESS,
            )

        if error_count:
            self.message_user(
                request,
                f"{error_count} facture(s) non validée(s).",
                level=messages.WARNING,
            )


class PurchaseReceiptLineInline(admin.TabularInline):
    model = PurchaseReceiptLine
    extra = 1
    fields = ("purchase_line", "quantity_received", "notes")

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.status != PurchaseReceipt.Status.DRAFT:
            return ("purchase_line", "quantity_received", "notes")
        return ()

    def has_add_permission(self, request, obj=None):
        if obj and obj.status != PurchaseReceipt.Status.DRAFT:
            return False
        return super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj and obj.status != PurchaseReceipt.Status.DRAFT:
            return False
        return super().has_delete_permission(request, obj)


@admin.register(PurchaseReceipt)
class PurchaseReceiptAdmin(admin.ModelAdmin):
    inlines = [PurchaseReceiptLineInline]

    list_display = (
        "receipt_number",
        "purchase",
        "receipt_date",
        "status",
        "created_at",
    )

    list_filter = ("status", "receipt_date")
    search_fields = (
        "receipt_number",
        "purchase__invoice_number",
        "purchase__supplier__name",
    )

    ordering = ("-receipt_date", "-created_at")
    list_per_page = 25

    actions = ["confirm_selected_receipts"]

    @admin.action(description="Confirmer les réceptions sélectionnées")
    def confirm_selected_receipts(self, request, queryset):
        success_count = 0
        error_count = 0

        for receipt in queryset:
            try:
                confirm_purchase_receipt(receipt.pk)
                success_count += 1

            except (ValidationError, PurchaseReceipt.DoesNotExist) as error:
                error_count += 1
                self.message_user(
                    request,
                    f"Réception {receipt.receipt_number} : {error}",
                    level=messages.ERROR,
                )

        if success_count:
            self.message_user(
                request,
                f"{success_count} réception(s) confirmée(s) avec succès.",
                level=messages.SUCCESS,
            )

        if error_count:
            self.message_user(
                request,
                f"{error_count} réception(s) non confirmée(s).",
                level=messages.WARNING,
            )

    def get_readonly_fields(self, request, obj=None):
        readonly = ["status"]

        if obj:
            if obj.status != PurchaseReceipt.Status.DRAFT:
                readonly.extend([
                    "purchase",
                    "receipt_number",
                    "receipt_date",
                    "notes",
                ])
            elif obj.lines.exists():
                readonly.append("purchase")

        return readonly

    def has_delete_permission(self, request, obj=None):
        if obj and obj.status != PurchaseReceipt.Status.DRAFT:
            return False

        return super().has_delete_permission(request, obj)


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = (
        "article",
        "movement_type",
        "quantity",
        "movement_date",
        "receipt_line",
    )

    list_filter = (
        "movement_type",
        "movement_date",
        "article",
    )

    search_fields = (
        "article__reference",
        "article__name",
        "notes",
    )

    ordering = ("-movement_date",)
    list_per_page = 50

    readonly_fields = (
        "article",
        "movement_type",
        "quantity",
        "receipt_line",
        "movement_date",
        "notes",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False