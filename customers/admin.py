from django.contrib import admin
from .models import Customer

@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)

    list_display = ("name", "code", "phone", "email")
    search_fields = ("name", "code", "phone")
    ordering = ("name",)
