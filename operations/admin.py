
from django.contrib import admin
from .models import TransportOperation


@admin.register(TransportOperation)
class TransportOperationAdmin(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return ("booking_container", "container") if obj else ()

    def has_delete_permission(self, request, obj=None):
        # Deleting a BT would silently reopen corrections on its dossier.
        return False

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
