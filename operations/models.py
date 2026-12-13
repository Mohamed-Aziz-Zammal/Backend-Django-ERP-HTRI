
from django.db import models


class TransportOperation(models.Model):

    bt_number = models.CharField(
        max_length=50,
        unique=True,
        
        verbose_name="N° Bon de Transport (BT)"
    )

    class OperationType(models.TextChoices):
        PICKUP = "PICKUP", "Enlèvement"
        DELIVERY = "DELIVERY", "Livraison"
        TRANSFER = "TRANSFER", "Transfert"
        RETURN = "RETURN", "Retour"
        OTHER = "OTHER", "Autre"

    container = models.ForeignKey(
        "logistics.Container",
        on_delete=models.PROTECT,
        related_name="transport_operations",
        verbose_name="Container"
    )

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="transport_operations",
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
        verbose_name="Chauffeur"
    )

    operation_date = models.DateTimeField(
        verbose_name="Date et heure de l'opération"
    )

    operation_type = models.CharField(
        max_length=20,
        choices=OperationType.choices,
        default=OperationType.OTHER,
        verbose_name="Type d'opération"
    )

    departure = models.CharField(
        max_length=255,
        verbose_name="Lieu de départ"
    )

    destination = models.CharField(
        max_length=255,
        verbose_name="Destination"
    )

    rotations = models.PositiveIntegerField(
        default=1,
        verbose_name="Nombre de rotations"
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        db_table = "operations_transport_operation"
        verbose_name = "Opération de transport"
        verbose_name_plural = "Opérations de transport"
        ordering = ["-operation_date"]

    def __str__(self):
        return (
            f"{self.container.container_number} - "
            f"{self.operation_date:%d/%m/%Y}"
        )
