
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone
from logistics.models import Container


class DispatchLoad(models.Model):
    class Route(models.TextChoices):
        DIRECT = "DIRECT", "Direct"
        PARK = "PARK", "Via parc HTRI"

    priority = models.PositiveIntegerField()
    route = models.CharField(max_length=6, choices=Route.choices)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["priority", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(priority__gt=0), name="positive_dispatch_priority"),
        ]


class DispatchItem(models.Model):
    stage = models.CharField(max_length=24, blank=True, default="")
    route_override = models.CharField(max_length=6, choices=DispatchLoad.Route.choices, blank=True)
    parked_at = models.DateTimeField(null=True, blank=True)
    park_operation = models.OneToOneField(
        "TransportOperation", related_name="park_item", on_delete=models.PROTECT, null=True, blank=True
    )
    load = models.ForeignKey(DispatchLoad, related_name="items", on_delete=models.CASCADE)
    booking_container = models.OneToOneField(
        "logistics.BookingContainer", related_name="dispatch_item", on_delete=models.PROTECT
    )
    operation = models.OneToOneField(
        "TransportOperation", related_name="dispatch_item", on_delete=models.PROTECT, null=True, blank=True
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)


class DispatchEvent(models.Model):
    item = models.ForeignKey(DispatchItem, on_delete=models.PROTECT, related_name="events")
    operation = models.ForeignKey("TransportOperation", on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(auto_now_add=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    description = models.CharField(max_length=255)


class DriverBonus(models.Model):
    operation = models.ForeignKey("TransportOperation", on_delete=models.PROTECT, related_name="bonuses")
    driver = models.ForeignKey("fleet.Driver", on_delete=models.PROTECT)
    date = models.DateField()
    reason = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=3)
    request_id = models.UUIDField(unique=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="positive_driver_bonus")]


class TransportOperation(models.Model):

    class OperationType(models.TextChoices):
        PICKUP = "PICKUP", "Enlèvement"
        DELIVERY = "DELIVERY", "Livraison"
        TRANSFER = "TRANSFER", "Transfert"
        RETURN = "RETURN", "Retour"
        OTHER = "OTHER", "Autre"

    class Flow(models.TextChoices):
        IMPORT = "IMPORT", "Import"
        EXPORT = "EXPORT", "Export"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planifiée"
        ASSIGNED = "ASSIGNED", "Affectée"
        IN_PROGRESS = "IN_PROGRESS", "En cours"
     
        COMPLETED = "COMPLETED", "Terminée"
        CANCELLED = "CANCELLED", "Annulée"

    bt_number = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="N° Bon de Transport (BT)"
    )

    booking_container = models.ForeignKey(
        "logistics.BookingContainer",
        on_delete=models.PROTECT,
        related_name="transport_operations",
        null=True,
        verbose_name="Conteneur du Booking"
    )

    flow = models.CharField(
        max_length=10,
        choices=Flow.choices,
        null=True,
        verbose_name="Import / Export"
    )

    container = models.ForeignKey(
        "logistics.Container",
        on_delete=models.PROTECT,
        related_name="transport_operations",
        verbose_name="Conteneur"
    )

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="transport_operations",
        null=True,
        blank=True,
        verbose_name="Camion"
    )

    trailer = models.ForeignKey(
        "fleet.Trailer",
        on_delete=models.PROTECT,
        related_name="transport_operations",
        null=True,
        blank=True,
        verbose_name="Remorque"
    )

    driver = models.ForeignKey(
        "fleet.Driver",
        on_delete=models.PROTECT,
        related_name="transport_operations",
        null=True,
        blank=True,
        verbose_name="Chauffeur"
    )

    planned_start_at = models.DateTimeField(
        verbose_name="Date et heure prévues de début"
    )

    customer_requested_at = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name="Rendez-vous client export"
    )

    planned_end_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Date et heure prévues de fin"
    )

    actual_started_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Date et heure réelles de début"
    )

    actual_ended_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Date et heure réelles de fin"
    )

    operation_type = models.CharField(
        max_length=20,
        choices=OperationType.choices,
        default=OperationType.OTHER,
        verbose_name="Type d'opération"
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PLANNED,
        verbose_name="Statut"
    )

    departure = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Lieu de départ"
    )

    destination = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Destination"
    )

    rotations = models.PositiveIntegerField(
        default=1,
        verbose_name="Nombre de rotations"
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Date de création"
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Date de modification"
    )

    class Meta:
        db_table = "operations_transport_operation"
        verbose_name = "Opération de transport"
        verbose_name_plural = "Opérations de transport"
        ordering = ["-planned_start_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking_container"], condition=Q(customer_requested_at__isnull=False),
                name="unique_export_appointment_per_link",
            ),
            models.CheckConstraint(
                condition=(
                    Q(planned_end_at__isnull=True)
                    | Q(planned_end_at__gt=models.F("planned_start_at"))
                ),
                name="operation_end_after_start"
            ),
            models.CheckConstraint(
                condition=(
                    Q(actual_ended_at__isnull=True)
                    | Q(actual_started_at__isnull=False)
                ),
                name="operation_actual_end_requires_start"
            ),
            models.CheckConstraint(
                condition=(
                    Q(actual_ended_at__isnull=True)
                    | Q(actual_ended_at__gte=models.F("actual_started_at"))
                ),
                name="operation_actual_end_after_start"
            ),
        ]

    # Statuses that require resources and a planned end.
    RESOURCE_REQUIRED_STATUSES = (
        Status.ASSIGNED,
        Status.IN_PROGRESS,
        
        Status.COMPLETED,
    )

    # Statuses that require an actual start.
    STARTED_STATUSES = (
        Status.IN_PROGRESS,
        
        Status.COMPLETED,
    )

    def clean(self):
        super().clean()

        errors = {}

        if self.booking_container_id and self.container_id:
            if self.booking_container.container_id != self.container_id:
                errors["booking_container"] = (
                    "Le conteneur sélectionné ne correspond pas "
                    "au conteneur du Booking."
                )

        if self.status == self.Status.PLANNED:
            if self.vehicle_id or self.driver_id or self.trailer_id:
                errors["status"] = (
                    "Une opération planifiée ne doit pas avoir "
                    "de ressources affectées."
                )

        if self.status in self.RESOURCE_REQUIRED_STATUSES:
            if not self.vehicle_id:
                errors["vehicle"] = "Le camion est obligatoire."
            if not self.driver_id:
                errors["driver"] = "Le chauffeur est obligatoire."
            
            if not self.planned_end_at:
                errors["planned_end_at"] = (
                    "La date de fin prévue est obligatoire."
                )

        if self.status in self.STARTED_STATUSES and not self.actual_started_at:
            errors["actual_started_at"] = (
                "La date de début réelle est obligatoire."
            )

        if self.status == self.Status.COMPLETED and not self.actual_ended_at:
            errors["actual_ended_at"] = (
                "La date de fin réelle est obligatoire."
            )

        if (
            self.planned_start_at
            and self.planned_end_at
            and self.planned_end_at <= self.planned_start_at
        ):
            errors["planned_end_at"] = (
                "La date de fin prévue doit être postérieure "
                "à la date de début."
            )

        if (
            self.actual_started_at
            and self.actual_ended_at
            and self.actual_ended_at < self.actual_started_at
        ):
            errors["actual_ended_at"] = (
                "La date de fin réelle doit être postérieure "
                "ou égale à la date de début réelle."
            )

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.container.container_number} - "
            f"{self.get_status_display()} - "
            f"{self.planned_start_at:%d/%m/%Y %H:%M}"
        )


class OperationHistory(models.Model):

    operation = models.ForeignKey(
        TransportOperation,
        on_delete=models.PROTECT,
        related_name="history",
        verbose_name="Opération"
    )

    previous_status = models.CharField(
        max_length=20,
        choices=TransportOperation.Status.choices,
        null=True,
        blank=True,
        verbose_name="Statut précédent"
    )

    new_status = models.CharField(
        max_length=20,
        choices=TransportOperation.Status.choices,
        verbose_name="Nouveau statut"
    )

        # Filled only when this change also moved the container to a new status.
    container_status_before = models.CharField(
        max_length=30,
        choices=Container.Status.choices,
        null=True,
        blank=True,
        verbose_name="Statut du conteneur avant"
    )

    container_status_after = models.CharField(
        max_length=30,
        choices=Container.Status.choices,
        null=True,
        blank=True,
        verbose_name="Statut du conteneur après"
    )

    changed_at = models.DateTimeField(
        default=timezone.now,
        verbose_name="Date du changement"
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operation_status_changes",
        verbose_name="Utilisateur"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    class Meta:
        db_table = "operations_operation_history"
        verbose_name = "Historique d'opération"
        verbose_name_plural = "Historiques des opérations"
        ordering = ["-changed_at"]

    def __str__(self):
        return (
            f"{self.operation_id} - "
            f"{self.get_new_status_display()} - "
            f"{self.changed_at:%d/%m/%Y %H:%M}"
        )
