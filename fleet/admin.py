
from django.contrib import admin
#from .models import VehicleOdometerReading
from .models import Vehicle, VehicleOdometerReading, FuelRefill , Trailer , Driver , RoadTollPayment

from django.utils.html import format_html

from .models import RoadTollPayment
from .services import get_road_toll_overview, get_road_toll_status



@admin.register(VehicleOdometerReading)
class VehicleOdometerReadingAdmin(admin.ModelAdmin):

    list_display = (
        "vehicle",
        "odometer_km",
        "reading_datetime",
        "source",
        "created_at",
    )

    list_filter = (
        "source",
        "reading_datetime",
        "vehicle",
    )

    search_fields = (
        "vehicle__registration_number",
    )

    date_hierarchy = "reading_datetime"

    readonly_fields = (
        "created_at",
    )

    ordering = (
        "-reading_datetime",
    )

    fieldsets = (
        ("Informations du relevé", {
            "fields": (
                "vehicle",
                "reading_datetime",
                "odometer_km",
                "source",
            )
        }),
        ("Autres informations", {
            "fields": (
                "notes",
                "created_at",
            )
        }),
    )





@admin.register(FuelRefill)
class FuelRefillAdmin(admin.ModelAdmin):

    list_display = (
        "odometer_reading",
        "driver",
        "liters",
        "unit_price",
        "total_cost",
        "is_full_tank",
    )

    list_filter = (
        "is_full_tank",
        "odometer_reading__reading_datetime",
        "driver",
    )

    search_fields = (
        "odometer_reading__vehicle__registration_number",
        "driver__full_name",
        "supplier",
        "invoice_number",
    )

    readonly_fields = ("created_at",)

    fieldsets = (
        ("Informations du ravitaillement", {
            "description": (
                "Cochez Plein du réservoir uniquement lorsque "
                "le réservoir est complètement rempli. "
                "Ce repère sert au calcul de la consommation réelle."
            ),
            "fields": (
                "odometer_reading",
                "driver",
                "liters",
                "unit_price",
                "is_full_tank",
            )
        }),
        ("Informations fournisseur", {
            "fields": (
                "supplier",
                "invoice_number",
            )
        }),
        ("Autres informations", {
            "fields": (
                "notes",
                "created_at",
            )
        }),
    )


class RoadTollStatusFilter(admin.SimpleListFilter):
    title = "Droit de passage"
    parameter_name = "road_toll"

    def lookups(self, request, model_admin):
        return [
            ("ATTENTION", "À traiter (expiré / bientôt / aucun paiement)"),
            (RoadTollPayment.Status.EXPIRED.value, "Expiré"),
            (RoadTollPayment.Status.EXPIRING_SOON.value, "Expire bientôt"),
            (RoadTollPayment.Status.NO_PAYMENT.value, "Aucun paiement"),
            (RoadTollPayment.Status.VALID.value, "Valide"),
        ]

    def queryset(self, request, queryset):
        value = self.value()

        if not value:
            return queryset

        if value == "ATTENTION":
            wanted = {
                RoadTollPayment.Status.EXPIRED.value,
                RoadTollPayment.Status.EXPIRING_SOON.value,
                RoadTollPayment.Status.NO_PAYMENT.value,
            }
        else:
            wanted = {value}

        vehicle_ids = [
            row["vehicle_id"]
            for row in get_road_toll_overview()
            if row["status"].value in wanted
        ]

        return queryset.filter(id__in=vehicle_ids)

@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = (
        "registration_number",
        "vehicle_type",
        "axle_count",
        "road_toll_status",
    )

    search_fields = (
        "registration_number",
        "vehicle_type",
        "axle_count",
    )

    
    list_filter = (
        RoadTollStatusFilter,
        "vehicle_type",
        "axle_count",
    )

    @admin.display(description="Droit de passage")
    def road_toll_status(self, obj):
        row = get_road_toll_status(obj)
        Status = RoadTollPayment.Status

        colors = {
            Status.VALID: "green",
            Status.EXPIRING_SOON: "darkorange",
            Status.EXPIRED: "red",
            Status.NO_PAYMENT: "gray",
        }

        text = row["status_label"]
        if row["valid_until"]:
            text = f"{text} - jusqu'au {row['valid_until']:%d/%m/%Y}"

        return format_html(
            '<strong style="color:{}">{}</strong>',
            colors[row["status"]],
            text,
        )


@admin.register(Trailer)
class TrailerAdmin(admin.ModelAdmin):
    list_display = (
        "registration_number",
        "trailer_type",
        "axle_count_min",
        "axle_count_max",
        "planned_tires_min",
        "planned_tires_max",
    )

    search_fields = ("registration_number",)
    ordering = ("registration_number",)


@admin.register(Driver)
class DriverAdmin(admin.ModelAdmin):
    list_display = (
        "full_name",
        "phone",
    )

    search_fields = (
        "full_name",
        "phone",
    )

    ordering = ("full_name",)


@admin.register(RoadTollPayment)
class RoadTollPaymentAdmin(admin.ModelAdmin):

    list_display = (
        "vehicle",
        "payment_date",
        "amount",
        "valid_from",
        "valid_until",
        "status_display",
    )

    list_filter = (
        "vehicle",
        "payment_date",
    )

    search_fields = (
        "vehicle__registration_number",
        "reference",
    )

    date_hierarchy = "payment_date"

    ordering = (
        "-payment_date",
    )

    readonly_fields = (
        "valid_from",
        "valid_until",
        "created_at",
    )

    fieldsets = (
        ("Paiement", {
            "fields": (
                "vehicle",
                "payment_date",
                "amount",
                "duration_months",
                "reference",
            )
        }),
        ("Validité (calculée)", {
            "fields": (
                "valid_from",
                "valid_until",
            )
        }),
        ("Autres informations", {
            "fields": (
                "notes",
                "created_at",
            )
        }),
    )

    @admin.display(description="Statut")
    def status_display(self, obj):
        return obj.get_status().label

    def has_delete_permission(self, request, obj=None):
        # Payment history must be kept.
        return False