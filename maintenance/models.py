
from django.db import models
from django.db.models import Q
from django.utils.functional import cached_property
from django.conf import settings
from django.core.exceptions import ValidationError

class TireType(models.Model):
    name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Type de pneu"
    )

    max_km = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Kilométrage maximum (km)",
        help_text="À définir selon les informations de HTRI"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_tire_type"
        verbose_name = "Type de pneu"
        verbose_name_plural = "Types de pneus"

    def __str__(self):
        return self.name


class Tire(models.Model):
    inventory_code = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Code interne du pneu"
    )

    tire_type = models.ForeignKey(
        TireType,
        on_delete=models.PROTECT,
        related_name="tires",
        verbose_name="Type de pneu"
    )

    brand = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Marque"
    )

    model = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Modèle"
    )

    serial_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Numéro de série"
    )

    manufacture_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Date de fabrication"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_tire"
        verbose_name = "Pneu"
        verbose_name_plural = "Pneus"

    def __str__(self):
        return f"{self.inventory_code} - {self.tire_type.name}"




class TireInstallation(models.Model):

    class Position(models.TextChoices):
        AV_GAUCHE = "AV_GAUCHE", "ESSIEU 1 - Avant gauche"
        AV_DROITE = "AV_DROITE", "ESSIEU 1 - Avant droite"

        AR_GAUCHE_INTERIEUR = (
            "AR_GAUCHE_INTERIEUR",
            "ESSIEU 2 - Arrière gauche intérieur"
        )

        AR_GAUCHE_EXTERIEUR = (
            "AR_GAUCHE_EXTERIEUR",
            "ESSIEU 2 - Arrière gauche extérieur"
        )

        AR_DROITE_INTERIEUR = (
            "AR_DROITE_INTERIEUR",
            "ESSIEU 2 - Arrière droite intérieur"
        )

        AR_DROITE_EXTERIEUR = (
            "AR_DROITE_EXTERIEUR",
            "ESSIEU 2 - Arrière droite extérieur"
        )

    tire = models.ForeignKey(
        Tire,
        on_delete=models.PROTECT,
        related_name="installations",
        verbose_name="Pneu"
    )

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="tire_installations",
        verbose_name="Camion"
    )

    position = models.CharField(
        max_length=30,
        choices=Position.choices,
        verbose_name="Position sur le camion"
    )

    installed_reading = models.ForeignKey(
        "fleet.VehicleOdometerReading",
        on_delete=models.PROTECT,
        related_name="tire_installations",
        verbose_name="Kilométrage au montage"
    )

    removed_reading = models.ForeignKey(
        "fleet.VehicleOdometerReading",
        on_delete=models.PROTECT,
        related_name="tire_removals",
        null=True,
        blank=True,
        verbose_name="Kilométrage au démontage"
    )

    removal_reason = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Motif de démontage"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Remarques"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def current_reading(self):
        if self.removed_reading_id:
            return self.removed_reading

        return self.vehicle.odometer_readings.order_by(
            "-reading_datetime"
        ).first()

    @property
    def kilometers_used(self):
        reading = self.current_reading

        if reading is None or self.installed_reading_id is None:
            return 0

        return max(
            0,
            reading.odometer_km - self.installed_reading.odometer_km
        )

    @property
    def usage_percentage(self):
        max_km = self.tire.tire_type.max_km

        if not max_km:
            return None

        return round(
            (self.kilometers_used / max_km) * 100,
            2
        )

    @property
    def remaining_km(self):
        max_km = self.tire.tire_type.max_km

        if not max_km:
            return None

        return max(0, max_km - self.kilometers_used)

    @property
    def status(self):
        if self.removed_reading_id:
            return "REMOVED"

        max_km = self.tire.tire_type.max_km

        if not max_km:
            return "NO_LIMIT"

        percentage = self.usage_percentage

        if percentage >= 100:
            return "LIMIT_REACHED"

        if percentage >= 80:
            return "WARNING"

        return "NORMAL"

    class Meta:
        db_table = "maintenance_tire_installation"
        ordering = ["-installed_reading__reading_datetime"]
        constraints = [
            models.UniqueConstraint(
                fields=["tire"],
                condition=Q(removed_reading__isnull=True),
                name="unique_active_installation_per_tire"
            ),
            models.UniqueConstraint(
                fields=["vehicle", "position"],
                condition=Q(removed_reading__isnull=True),
                name="unique_active_tire_per_position"
            ),
        ]
        verbose_name = "Montage de pneu"
        verbose_name_plural = "Historique des pneus"

    def clean(self):
        from django.core.exceptions import ValidationError

        super().clean()

        errors = {}

        if self.vehicle_id and self.installed_reading_id:
            if self.installed_reading.vehicle_id != self.vehicle_id:
                errors["installed_reading"] = (
                    "La lecture kilométrique doit appartenir au même camion."
                )

        if self.vehicle_id and self.removed_reading_id:
            if self.removed_reading.vehicle_id != self.vehicle_id:
                errors["removed_reading"] = (
                    "La lecture kilométrique doit appartenir au même camion."
                )

        if self.installed_reading_id and self.removed_reading_id:

            if (
                self.removed_reading.reading_datetime
                < self.installed_reading.reading_datetime
            ):
                errors["removed_reading"] = (
                    "La date de démontage ne peut pas précéder "
                    "la date de montage."
                )

            if (
                self.removed_reading.odometer_km
                < self.installed_reading.odometer_km
            ):
                errors["removed_reading"] = (
                    "Le kilométrage au démontage ne peut pas être "
                    "inférieur au kilométrage au montage."
                )

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.tire.inventory_code} - "
            f"{self.vehicle.registration_number} - "
            f"{self.position}"
        )



class TireInspection(models.Model):

    class Result(models.TextChoices):
        BON_ETAT = "BON_ETAT", "Bon état"
        REPARABLE = "REPARABLE", "Réparable"
        A_REMPLACER = "A_REMPLACER", "À remplacer"

    installation = models.ForeignKey(
        TireInstallation,
        on_delete=models.PROTECT,
        related_name="inspections",
        verbose_name="Installation du pneu"
    )

    odometer_reading = models.ForeignKey(
        "fleet.VehicleOdometerReading",
        on_delete=models.PROTECT,
        related_name="tire_inspections",
        verbose_name="Lecture kilométrique"
    )

    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="tire_inspections",
        verbose_name="Inspecté par"
    )

    result = models.CharField(
        max_length=20,
        choices=Result.choices,
        verbose_name="Résultat de l'inspection"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_tire_inspection"
        ordering = ["-odometer_reading__reading_datetime"]
        constraints = [
            models.UniqueConstraint(
                fields=["installation", "odometer_reading"],
                name="unique_tire_inspection_per_reading"
            )
        ]
        verbose_name = "Inspection de pneu"
        verbose_name_plural = "Inspections des pneus"

    
    def clean(self):
        from django.core.exceptions import ValidationError

        super().clean()
        errors = {}

        if self.installation_id and self.odometer_reading_id:
            installation = self.installation
            reading = self.odometer_reading

            if reading.vehicle_id != installation.vehicle_id:
                errors["odometer_reading"] = (
                    "La lecture doit appartenir au même camion."
                )

            else:
                if (
                    installation.installed_reading_id
                    and reading.reading_datetime
                    < installation.installed_reading.reading_datetime
                ):
                    errors["odometer_reading"] = (
                        "L'inspection ne peut pas précéder le montage."
                    )

                elif (
                    installation.removed_reading_id
                    and reading.reading_datetime
                    > installation.removed_reading.reading_datetime
                ):
                    errors["odometer_reading"] = (
                        "L'inspection ne peut pas être postérieure au démontage."
                    )

                elif (
                    installation.installed_reading_id
                    and reading.odometer_km
                    < installation.installed_reading.odometer_km
                ):
                    errors["odometer_reading"] = (
                        "Le kilométrage est inférieur au kilométrage au montage."
                    )

        if errors:
            raise ValidationError(errors)


    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.installation.tire.inventory_code} - "
            f"{self.get_result_display()}"
        )


class MaintenanceCategory(models.Model):
    name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Categorie de maintenance"
    )

    description = models.TextField(
        blank=True,
        verbose_name="Description"
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name="Active"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_category"
        ordering = ["name"]
        verbose_name = "Categorie de maintenance"
        verbose_name_plural = "Categories de maintenance"

    def __str__(self):
        return self.name


class MaintenanceIntervention(models.Model):

    class Status(models.TextChoices):
        OPEN = "OPEN", "Ouverte"
        IN_PROGRESS = "IN_PROGRESS", "En cours"
        COMPLETED = "COMPLETED", "Terminee"
        CANCELLED = "CANCELLED", "Annulee"

    reference = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Reference intervention"
    )

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="maintenance_interventions",
        null=True,
        blank=True,
        verbose_name="Camion"
    )

    trailer = models.ForeignKey(
        "fleet.Trailer",
        on_delete=models.PROTECT,
        related_name="maintenance_interventions",
        null=True,
        blank=True,
        verbose_name="Remorque"
    )

    category = models.ForeignKey(
        MaintenanceCategory,
        on_delete=models.SET_NULL,
        related_name="interventions",
        null=True,
        blank=True,
        verbose_name="Categorie"
    )

    intervention_date = models.DateField(
        verbose_name="Date intervention"
    )

    odometer_km = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name="Kilometrage (km)"
    )

    description = models.TextField(
        verbose_name="Intervention / reparation"
    )

    diagnosis = models.TextField(
        blank=True,
        verbose_name="Diagnostic"
    )

    supplier = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Fournisseur"
    )

    invoice_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Numero facture"
    )

    next_maintenance_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Prochain entretien"
    )

    next_maintenance_km = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name="Prochain entretien (km)"
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        verbose_name="Statut"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "maintenance_intervention"
        ordering = ["-intervention_date", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(vehicle__isnull=False, trailer__isnull=True)
                    | Q(vehicle__isnull=True, trailer__isnull=False)
                ),
                name="maintenance_exactly_one_asset"
            )
        ]
        verbose_name = "Intervention de maintenance"
        verbose_name_plural = "Interventions de maintenance"

    def __str__(self):
        return self.reference


class MaintenanceCostLine(models.Model):

    class CostType(models.TextChoices):
        PART = "PART", "Piece de rechange"
        LABOR = "LABOR", "Main-d'oeuvre"
        CONSUMABLE = "CONSUMABLE", "Consommable"
        SERVICE = "SERVICE", "Service"
        OTHER = "OTHER", "Autre frais"

    intervention = models.ForeignKey(
        MaintenanceIntervention,
        on_delete=models.CASCADE,
        related_name="cost_lines",
        verbose_name="Intervention"
    )

    cost_type = models.CharField(
        max_length=20,
        choices=CostType.choices,
        verbose_name="Type de cout"
    )

    description = models.CharField(
        max_length=255,
        verbose_name="Designation"
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name="Quantite"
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
        default=0,
        verbose_name="Montant (TND)"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_cost_line"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(quantity__isnull=True, unit_price__isnull=True)
                    | Q(quantity__isnull=False, unit_price__isnull=False)
                ),
                name="maintenance_cost_quantity_price_pair"
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=0),
                name="maintenance_cost_amount_nonnegative"
            ),
            models.CheckConstraint(
                condition=Q(quantity__isnull=True) | Q(quantity__gt=0),
                name="maintenance_cost_quantity_positive"
            ),
            models.CheckConstraint(
                condition=Q(unit_price__isnull=True) | Q(unit_price__gte=0),
                name="maintenance_cost_unit_price_nonnegative"
            ),
        ]
        verbose_name = "Ligne de cout"
        verbose_name_plural = "Lignes de cout"

    def save(self, *args, **kwargs):
        if self.quantity is not None and self.unit_price is not None:
            self.amount = self.quantity * self.unit_price

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.intervention.reference} - {self.description}"


class MaintenanceSetting(models.Model):
    oil_change_interval_km = models.PositiveIntegerField(
        default=20000,
        verbose_name="Duree entre vidanges (km)"
    )

    oil_change_warning_km = models.PositiveIntegerField(
        default=2000,
        verbose_name="Seuil d'alerte vidange (km)"
    )

    class Meta:
        db_table = "maintenance_setting"
        verbose_name = "Parametre de maintenance"
        verbose_name_plural = "Parametres de maintenance"

    def save(self, *args, **kwargs):
        self.pk = 1
        self.full_clean()
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, created = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return (
            f"Vidange tous les {self.oil_change_interval_km:,} km"
        )


class OilChange(models.Model):
    intervention = models.OneToOneField(
        MaintenanceIntervention,
        on_delete=models.PROTECT,
        related_name="oil_change",
        verbose_name="Intervention de maintenance"
    )

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="oil_changes",
        verbose_name="Camion"
    )

    odometer_reading = models.ForeignKey(
        "fleet.VehicleOdometerReading",
        on_delete=models.PROTECT,
        related_name="oil_changes",
        verbose_name="Lecture kilometrique"
    )

    oil_type = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Type d'huile"
    )

    quantity_liters = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Quantite d'huile (litres)"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_oil_change"
        ordering = ["-odometer_reading__reading_datetime"]
        verbose_name = "Vidange"
        verbose_name_plural = "Vidanges"

    def clean(self):
        super().clean()

        if self.intervention_id and self.vehicle_id:
            if self.intervention.vehicle_id != self.vehicle_id:
                raise ValidationError(
                    "L'intervention doit concerner le meme camion."
                )

        if self.odometer_reading_id and self.vehicle_id:
            if self.odometer_reading.vehicle_id != self.vehicle_id:
                raise ValidationError(
                    "La lecture kilometrique doit appartenir au meme camion."
                )

        if self.intervention_id and self.odometer_reading_id:
            if self.intervention.odometer_km is not None:
                if self.intervention.odometer_km != self.odometer_reading.odometer_km:
                    raise ValidationError(
                        "Le kilometrage de l'intervention doit correspondre a la lecture."
                    )

        if self.quantity_liters is not None and self.quantity_liters <= 0:
            raise ValidationError(
                "La quantite d'huile doit etre superieure a zero."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Vidange - {self.vehicle} - {self.odometer_reading.odometer_km} km"