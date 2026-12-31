
from decimal import Decimal, ROUND_HALF_UP

from django.db import models, transaction
from django.core.exceptions import ValidationError
from django.db.models import Q


class UnitOfMeasure(models.Model):
    code = models.CharField(
        max_length=10,
        unique=True,
        verbose_name="Code"
    )
    name = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Nom"
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Actif"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_unit_of_measure"
        verbose_name = "Unité de mesure"
        verbose_name_plural = "Unités de mesure"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class InventoryCategory(models.Model):
    name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Nom"
    )
    description = models.TextField(
        blank=True,
        verbose_name="Description"
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Actif"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_category"
        verbose_name = "Catégorie de stock"
        verbose_name_plural = "Catégories de stock"
        ordering = ["name"]

    def __str__(self):
        return self.name



class InventoryArticle(models.Model):
    reference = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Référence"
    )
    name = models.CharField(
        max_length=200,
        verbose_name="Désignation"
    )
    category = models.ForeignKey(
        InventoryCategory,
        on_delete=models.PROTECT,
        related_name="articles",
        verbose_name="Catégorie"
    )
    unit = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        related_name="articles",
        verbose_name="Unité de mesure"
    )
    description = models.TextField(
        blank=True,
        verbose_name="Description"
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Actif"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_article"
        verbose_name = "Article de stock"
        verbose_name_plural = "Articles de stock"
        ordering = ["name"]

    def __str__(self):
        return f"{self.reference} - {self.name}"



class Supplier(models.Model):
    code = models.CharField(
        max_length=30,
        unique=True,
        verbose_name="Code fournisseur"
    )
    name = models.CharField(
        max_length=200,
        verbose_name="Nom du fournisseur"
    )
    phone = models.CharField(
        max_length=30,
        blank=True,
        verbose_name="Téléphone"
    )
    email = models.EmailField(
        blank=True,
        verbose_name="Email"
    )
    address = models.TextField(
        blank=True,
        verbose_name="Adresse"
    )
    tax_identifier = models.CharField(
        max_length=50,
        blank=True,
        verbose_name="Matricule fiscal"
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Actif"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_supplier"
        verbose_name = "Fournisseur"
        verbose_name_plural = "Fournisseurs"
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} - {self.name}"



class Purchase(models.Model):

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Brouillon"
        VALIDATED = "VALIDATED", "Validée"
        CANCELLED = "CANCELLED", "Annulée"

    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="purchases",
        verbose_name="Fournisseur"
    )

    invoice_number = models.CharField(
        max_length=100,
        verbose_name="Numéro de facture"
    )

    invoice_date = models.DateField(
        verbose_name="Date de facture"
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        verbose_name="Statut"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_purchase"
        ordering = ["-invoice_date", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "invoice_number"],
                name="unique_supplier_invoice"
            )
        ]
        verbose_name = "Facture d'achat"
        verbose_name_plural = "Factures d'achat"

    def __str__(self):
        return f"{self.supplier.name} - {self.invoice_number}"


class PurchaseLine(models.Model):

    class LineType(models.TextChoices):
        STOCK = "STOCK", "Achat pour stock"
        DIRECT = "DIRECT", "Achat direct"

    purchase = models.ForeignKey(
        Purchase,
        on_delete=models.PROTECT,
        related_name="lines",
        verbose_name="Facture d'achat"
    )

    line_type = models.CharField(
        max_length=10,
        choices=LineType.choices,
        verbose_name="Type d'achat"
    )

    article = models.ForeignKey(
        InventoryArticle,
        on_delete=models.PROTECT,
        related_name="purchase_lines",
        null=True,
        blank=True,
        verbose_name="Article"
    )

    description = models.CharField(
        max_length=255,
        verbose_name="Désignation"
    )

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="direct_purchase_lines",
        null=True,
        blank=True,
        verbose_name="Camion bénéficiaire"
    )

    trailer = models.ForeignKey(
        "fleet.Trailer",
        on_delete=models.PROTECT,
        related_name="direct_purchase_lines",
        null=True,
        blank=True,
        verbose_name="Remorque bénéficiaire"
    )

    intervention = models.ForeignKey(
        "maintenance.MaintenanceIntervention",
        on_delete=models.PROTECT,
        related_name="purchase_lines",
        null=True,
        blank=True,
        verbose_name="Intervention de maintenance"
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name="Quantité"
    )

    unit_price = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name="Prix unitaire (TND)"
    )

    amount = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name="Montant (TND)"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_purchase_line"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(quantity__isnull=True)
                    | Q(quantity__gt=0)
                ),
                name="purchase_line_quantity_positive"
            ),
            models.CheckConstraint(
                condition=(
                    Q(unit_price__isnull=True)
                    | Q(unit_price__gte=0)
                ),
                name="purchase_line_unit_price_nonnegative"
            ),
            models.CheckConstraint(
                condition=(
                    Q(amount__isnull=True)
                    | Q(amount__gte=0)
                ),
                name="purchase_line_amount_nonnegative"
            ),
            models.CheckConstraint(
                condition=(
                    Q(line_type="STOCK", article__isnull=False,
                      quantity__isnull=False,
                      vehicle__isnull=True,
                      trailer__isnull=True,
                      intervention__isnull=True)
                    |
                    Q(line_type="DIRECT",
                      vehicle__isnull=False,
                      trailer__isnull=True)
                    |
                    Q(line_type="DIRECT",
                      vehicle__isnull=True,
                      trailer__isnull=False)
                ),
                name="purchase_line_type_requirements"
            ),
        ]
        verbose_name = "Ligne de facture d'achat"
        verbose_name_plural = "Lignes de facture d'achat"

    def clean(self):
        super().clean()

        if (
            self.quantity is not None
            and self.unit_price is not None
        ):
            self.amount = (self.quantity * self.unit_price).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            self._meta.get_field("amount").clean(self.amount, self)

        if self.intervention_id:
            if self.line_type != self.LineType.DIRECT:
                raise ValidationError({
                    "intervention": (
                        "Une intervention est autorisée uniquement "
                        "pour un achat direct."
                    )
                })

            intervention = self.intervention

            if intervention.vehicle_id != self.vehicle_id:
                raise ValidationError({
                    "intervention": (
                        "Le camion de l'intervention doit correspondre "
                        "au camion bénéficiaire."
                    )
                })

            if intervention.trailer_id != self.trailer_id:
                raise ValidationError({
                    "intervention": (
                        "La remorque de l'intervention doit correspondre "
                        "à la remorque bénéficiaire."
                    )
                })

    def save(self, *args, **kwargs):
        with transaction.atomic():
            purchase = Purchase.objects.select_for_update().get(
                pk=self.purchase_id
            )

            if purchase.status != Purchase.Status.DRAFT:
                raise ValidationError(
                    "Impossible de modifier les lignes d'une facture "
                    "validée ou annulée."
                )

            self.full_clean()
            super().save(*args, **kwargs)


    def delete(self, *args, **kwargs):
        with transaction.atomic():
            purchase = Purchase.objects.select_for_update().get(
                pk=self.purchase_id
            )

            if purchase.status != Purchase.Status.DRAFT:
                raise ValidationError(
                    "Impossible de supprimer les lignes d'une facture "
                    "validée ou annulée."
                )

            return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.purchase.invoice_number} - {self.description}"



class PurchaseReceipt(models.Model):

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Brouillon"
        CONFIRMED = "CONFIRMED", "Confirmée"
        CANCELLED = "CANCELLED", "Annulée"

    purchase = models.ForeignKey(
        Purchase,
        on_delete=models.PROTECT,
        related_name="receipts",
        verbose_name="Facture d'achat"
    )

    receipt_number = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Numéro de réception"
    )

    receipt_date = models.DateField(
        verbose_name="Date de réception"
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        verbose_name="Statut"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_purchase_receipt"
        ordering = ["-receipt_date", "-created_at"]
        verbose_name = "Réception d'achat"
        verbose_name_plural = "Réceptions d'achat"

    def __str__(self):
        return self.receipt_number


class PurchaseReceiptLine(models.Model):

    receipt = models.ForeignKey(
        PurchaseReceipt,
        on_delete=models.PROTECT,
        related_name="lines",
        verbose_name="Réception"
    )

    purchase_line = models.ForeignKey(
        PurchaseLine,
        on_delete=models.PROTECT,
        related_name="receipt_lines",
        verbose_name="Ligne de facture"
    )

    quantity_received = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        verbose_name="Quantité reçue"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_purchase_receipt_line"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity_received__gt=0),
                name="receipt_line_quantity_positive"
            ),
            models.UniqueConstraint(
                fields=["receipt", "purchase_line"],
                name="unique_purchase_line_per_receipt"
            ),
        ]
        verbose_name = "Ligne de réception"
        verbose_name_plural = "Lignes de réception"

    def __str__(self):
        return (
            f"{self.receipt.receipt_number} - "
            f"{self.purchase_line.description}"
        )


class StockMovement(models.Model):

    class MovementType(models.TextChoices):
        IN = "IN", "Entrée"
        OUT = "OUT", "Sortie"

    article = models.ForeignKey(
        InventoryArticle,
        on_delete=models.PROTECT,
        related_name="stock_movements",
        verbose_name="Article"
    )

    movement_type = models.CharField(
        max_length=10,
        choices=MovementType.choices,
        verbose_name="Type de mouvement"
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        verbose_name="Quantité"
    )

    receipt_line = models.OneToOneField(
        PurchaseReceiptLine,
        on_delete=models.PROTECT,
        related_name="stock_movement",
        null=True,
        blank=True,
        verbose_name="Ligne de réception"
    )

    movement_date = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Date du mouvement"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    class Meta:
        db_table = "inventory_stock_movement"
        ordering = ["-movement_date"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="stock_movement_quantity_positive"
            ),
        ]
        verbose_name = "Mouvement de stock"
        verbose_name_plural = "Mouvements de stock"

    def __str__(self):
        return (
            f"{self.article.reference} - "
            f"{self.movement_type} - {self.quantity}"
        )
