
from django.contrib import admin
#from .models import VehicleOdometerReading
from .models import Vehicle, VehicleOdometerReading, FuelRefill , Trailer , Driver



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
    )

    list_filter = (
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
            "fields": (
                "odometer_reading",
                "driver",
                "liters",
                "unit_price",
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

@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = (
        "registration_number",
        "vehicle_type",
        "axle_count",
    )

    search_fields = (
        "registration_number",
        "vehicle_type",
    )

    list_filter = (
        "vehicle_type",
        "axle_count",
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