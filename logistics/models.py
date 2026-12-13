
from django.db import models
from customers.models import Customer


class Dossier(models.Model):
    dossier_reference = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Référence dossier"
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="dossiers",
        verbose_name="Client"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "logistics_dossier"
        verbose_name = "Dossier"
        verbose_name_plural = "Dossiers"
        ordering = ["-created_at"]

    def __str__(self):
        return self.dossier_reference


class Booking(models.Model):
    dossier = models.OneToOneField(
        Dossier,
        on_delete=models.PROTECT,
        related_name="booking",
        verbose_name="Dossier"
    )
    booking_reference = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Référence Booking"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "logistics_booking"
        verbose_name = "Booking"
        verbose_name_plural = "Bookings"
        ordering = ["-created_at"]

    def __str__(self):
        return self.booking_reference


class Container(models.Model):
    container_number = models.CharField(
        max_length=20,
        unique=True,
        verbose_name="Numéro de conteneur"
    )
    container_type = models.CharField(
        max_length=30,
        blank=True,
        verbose_name="Type de conteneur"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "logistics_container"
        verbose_name = "Conteneur"
        verbose_name_plural = "Conteneurs"
        ordering = ["container_number"]

    def __str__(self):
        return self.container_number


class BookingContainer(models.Model):
    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name="booking_containers"
    )
    container = models.ForeignKey(
        Container,
        on_delete=models.PROTECT,
        related_name="booking_history"
    )
    seal_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Numéro de scellé"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "logistics_booking_container"
        verbose_name = "Conteneur du Booking"
        verbose_name_plural = "Conteneurs des Bookings"
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "container"],
                name="unique_container_per_booking"
            )
        ]

    def __str__(self):
        return f"{self.booking.booking_reference} - {self.container.container_number}"


# Create your models here.
