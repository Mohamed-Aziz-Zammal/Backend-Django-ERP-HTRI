from django.contrib import admin
from .models import Customer

@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "phone", "email")
    search_fields = ("name", "code", "phone")
    ordering = ("name",)
