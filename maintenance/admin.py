
from django.contrib import admin
from .models import (
    TireType,
    Tire,
    TireInstallation,
    TireInspection,
    MaintenanceCategory,
    MaintenanceIntervention,
    MaintenanceCostLine,
    MaintenanceSetting,
    OilChange,
)


@admin.register(TireType)
class TireTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "max_km")
    search_fields = ("name",)


@admin.register(Tire)
class TireAdmin(admin.ModelAdmin):
    list_display = (
        "inventory_code",
        "tire_type",
        "brand",
        "model",
        "serial_number",
    )
    list_filter = ("tire_type", "brand")
    search_fields = (
        "inventory_code",
        "serial_number",
        "brand",
        "model",
    )



@admin.register(TireInstallation)
class TireInstallationAdmin(admin.ModelAdmin):
    list_display = (
        "tire",
        "vehicle",
        "position",
        "installed_reading",
        "kilometers_used",
        "usage_percentage",
        "remaining_km",
        "status",
        "removed_reading",
        "removal_reason",
    )

    @admin.display(description="Km utilisés")
    def kilometers_used(self, obj):
        return obj.kilometers_used

    @admin.display(description="Consommation (%)")
    def usage_percentage(self, obj):
        value = obj.usage_percentage
        return f"{value} %" if value is not None else "-"

    @admin.display(description="Km restants")
    def remaining_km(self, obj):
        value = obj.remaining_km
        return f"{value:,} km" if value is not None else "-"

    @admin.display(description="État")
    def status(self, obj):
        labels = {
            "NORMAL": "Normal",
            "WARNING": "À contrôler",
            "LIMIT_REACHED": "Limite atteinte",
            "REMOVED": "Démonté",
            "NO_LIMIT": "Sans limite définie",
        }
        return labels.get(obj.status, obj.status)

    list_filter = (
        "vehicle",
        "position",
        "installed_reading__reading_datetime",
    )

    search_fields = (
        "tire__inventory_code",
        "tire__serial_number",
        "vehicle__registration_number",
    )

    autocomplete_fields = (
        "tire",
        "vehicle",
        "installed_reading",
        "removed_reading",
    )

    readonly_fields = ("created_at",)

    ordering = (
        "-installed_reading__reading_datetime",
    )

    fieldsets = (
        ("Informations du pneu", {
            "fields": (
                "tire",
                "vehicle",
                "position",
            )
        }),
        ("Kilométrage", {
            "fields": (
                "installed_reading",
                "removed_reading",
            )
        }),
        ("Démontage", {
            "fields": (
                "removal_reason",
            )
        }),
        ("Autres informations", {
            "fields": (
                "notes",
                "created_at",
            )
        }),
    )

@admin.register(TireInspection)
class TireInspectionAdmin(admin.ModelAdmin):
    list_display = (
        "installation",
        "odometer_reading",
        "result",
        "inspected_by",
        "created_at",
    )

    list_filter = (
        "result",
        "odometer_reading__reading_datetime",
    )

    search_fields = (
        "installation__tire__inventory_code",
        "installation__vehicle__registration_number",
        "inspected_by__username",
    )

    raw_id_fields = (
        "installation",
        "odometer_reading",
    )

    readonly_fields = (
        "inspected_by",
        "created_at",
    )

    ordering = (
        "-odometer_reading__reading_datetime",
    )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.inspected_by = request.user

        super().save_model(request, obj, form, change)

@admin.register(MaintenanceCategory)
class MaintenanceCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    ordering = ("name",)


class MaintenanceCostLineInline(admin.TabularInline):
    model = MaintenanceCostLine
    extra = 1


@admin.register(MaintenanceIntervention)
class MaintenanceInterventionAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "intervention_date",
        "vehicle",
        "trailer",
        "category",
        "status",
        "supplier",
    )
    list_filter = ("status", "category", "intervention_date")
    search_fields = (
        "reference",
        "vehicle__registration_number",
        "trailer__registration_number",
        "supplier",
        "invoice_number",
        "description",
    )
    date_hierarchy = "intervention_date"
    ordering = ("-intervention_date",)
    inlines = [MaintenanceCostLineInline]


@admin.register(MaintenanceCostLine)
class MaintenanceCostLineAdmin(admin.ModelAdmin):
    list_display = (
        "intervention",
        "cost_type",
        "description",
        "quantity",
        "unit_price",
        "amount",
    )
    list_filter = ("cost_type",)
    search_fields = (
        "intervention__reference",
        "description",
    )

@admin.register(MaintenanceSetting)
class MaintenanceSettingAdmin(admin.ModelAdmin):
    list_display = (
        "oil_change_interval_km",
        "oil_change_warning_km",
    )

    fields = (
        "oil_change_interval_km",
        "oil_change_warning_km",
    )

    def has_add_permission(self, request):
        return not MaintenanceSetting.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OilChange)
class OilChangeAdmin(admin.ModelAdmin):
    list_display = (
        "vehicle",
        "odometer_reading",
        "oil_type",
        "quantity_liters",
        "intervention",
        "created_at",
    )

    list_filter = (
        "vehicle",
        "odometer_reading__reading_datetime",
    )

    search_fields = (
        "vehicle__registration_number",
        "intervention__reference",
        "oil_type",
    )

    autocomplete_fields = (
        "vehicle",
        "odometer_reading",
        "intervention",
    )

    readonly_fields = (
        "created_at",
    )

    ordering = (
        "-odometer_reading__reading_datetime",
    )