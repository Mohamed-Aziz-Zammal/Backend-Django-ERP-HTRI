from django.contrib import admin
from .models import Dossier, Booking, Container, BookingContainer


@admin.register(Dossier)
class DossierAdmin(admin.ModelAdmin):
    list_display = ("dossier_reference", "customer", "created_at")
    search_fields = ("dossier_reference", "customer__name")


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("booking_reference", "dossier", "created_at")
    search_fields = ("booking_reference", "dossier__dossier_reference")


@admin.register(Container)
class ContainerAdmin(admin.ModelAdmin):
    list_display = ("container_number", "container_type", "created_at")
    search_fields = ("container_number",)


@admin.register(BookingContainer)
class BookingContainerAdmin(admin.ModelAdmin):
    list_display = ("booking", "container", "seal_number", "assigned_at")
    search_fields = ("booking__booking_reference", "container__container_number")