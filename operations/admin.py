
from django.contrib import admin
from .models import TransportOperation


@admin.register(TransportOperation)
class TransportOperationAdmin(admin.ModelAdmin):
    list_display = (
        "bt_number",
        "operation_date",
        "operation_type",
        "container",
        "vehicle",
        "trailer",
        "driver",
        "departure",
        "destination",
    )

    list_filter = (
        "operation_type",
        "operation_date",
    )

    search_fields = (
        "bt_number",
        "container__container_number",
        "vehicle__registration_number",
        "trailer__registration_number",
        "driver__full_name",
        "departure",
        "destination",
    )

    date_hierarchy = "operation_date"

    ordering = ("-operation_date",)

    list_per_page = 25
