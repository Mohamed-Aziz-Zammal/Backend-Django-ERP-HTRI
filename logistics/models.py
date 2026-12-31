
from django.db import models
from django.conf import settings
from customers.models import Customer
from django.utils import timezone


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


class DossierTransport(models.Model):
    class Flow(models.TextChoices):
        EXPORT = "EXPORT", "Export"
        IMPORT = "IMPORT", "Import"

    dossier = models.OneToOneField(Dossier, on_delete=models.CASCADE, related_name="transport")
    flow = models.CharField(max_length=6, choices=Flow.choices)
    total_price = models.DecimalField(max_digits=15, decimal_places=3)
    contact_phone = models.CharField(max_length=30)
    customer_location = models.CharField(max_length=255)
    vessel_at = models.DateTimeField()
    vessel_name = models.CharField(max_length=100, blank=True)
    expected_quantity = models.PositiveIntegerField()
    container_type = models.CharField(max_length=30, blank=True)
    shipping_line = models.CharField(max_length=100, blank=True)
    customer_instructions = models.CharField(max_length=1000, blank=True)
    empty_return_location = models.CharField(max_length=255, blank=True)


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

    class Status(models.TextChoices):
        EMPTY_IN_STORAGE = "EMPTY_IN_STORAGE", "Vide au dépôt"
        OUT_FOR_LOADING = "OUT_FOR_LOADING", "Sorti pour chargement"
        LOADED = "LOADED", "Chargé"
        SHIPPED = "SHIPPED", "Expédié"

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
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.EMPTY_IN_STORAGE,
        verbose_name="Statut actuel"
    )
    status_updated_at = models.DateTimeField(
        default=timezone.now,
        verbose_name="Date de dernière modification du statut"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Date de création"
    )

    class Meta:
        db_table = "logistics_container"
        verbose_name = "Conteneur"
        verbose_name_plural = "Conteneurs"
        ordering = ["container_number"]

    def __str__(self):
        return self.container_number


class ContainerMovement(models.Model):
    container = models.ForeignKey(
        Container,
        on_delete=models.PROTECT,
        related_name="movements",
        verbose_name="Conteneur"
    )
    previous_status = models.CharField(
        max_length=30,
        choices=Container.Status.choices,
        verbose_name="Statut précédent"
    )
    new_status = models.CharField(
        max_length=30,
        choices=Container.Status.choices,
        verbose_name="Nouveau statut"
    )
    moved_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Date du mouvement"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="container_movements",
        verbose_name="Utilisateur"
    )
    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    class Meta:
        db_table = "logistics_container_movement"
        verbose_name = "Mouvement de conteneur"
        verbose_name_plural = "Mouvements des conteneurs"
        ordering = ["-moved_at"]

    def __str__(self):
        return (
            f"{self.container.container_number}: "
            f"{self.get_previous_status_display()} → "
            f"{self.get_new_status_display()}"
        )


class BookingContainer(models.Model):
    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name="booking_containers",
        verbose_name="Booking"
    )
    container = models.ForeignKey(
        Container,
        on_delete=models.PROTECT,
        related_name="booking_history",
        verbose_name="Conteneur"
    )
    seal_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Numéro de scellé"
    )
    assigned_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Date d'affectation"
    )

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
        return (
            f"{self.booking.booking_reference} - "
            f"{self.container.container_number}"
        )
