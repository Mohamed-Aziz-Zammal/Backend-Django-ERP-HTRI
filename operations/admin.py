
from django.contrib import admin
from .models import TransportOperation


@admin.register(TransportOperation)
class TransportOperationAdmin(admin.ModelAdmin):
    list_display = (
        "bt_number",
        "planned_start_at",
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
        "planned_start_at",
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

    date_hierarchy = "planned_start_at"

    ordering = ("-planned_start_at",)

    list_per_page = 25
