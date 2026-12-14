
from django.db import models
from django.core.exceptions import ValidationError
from django.db.models import Max, Min


class Vehicle(models.Model):
    registration_number = models.CharField(
        max_length=30,
        unique=True,
        verbose_name="Matricule"
    )
    vehicle_type = models.CharField(
        max_length=100,
        verbose_name="Type de camion"
    )
    axle_count = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="Nombre d'essieux"
    )

    class Meta:
        db_table = "fleet_vehicle"
        verbose_name = "Camion"
        verbose_name_plural = "Camions"

    def __str__(self):
        return self.registration_number


class Driver(models.Model):
    full_name = models.CharField(
        max_length=200,
        verbose_name="Nom et prénom"
    )
    phone = models.CharField(
        max_length=30,
        blank=True,
        verbose_name="Téléphone"
    )

    class Meta:
        db_table = "fleet_driver"
        verbose_name = "Chauffeur"
        verbose_name_plural = "Chauffeurs"

    def __str__(self):
        return self.full_name


# Create your models here.



class VehicleOdometerReading(models.Model):

    class Source(models.TextChoices):
        FUEL = "FUEL", "Ravitaillement carburant"
        MAINTENANCE = "MAINTENANCE", "Entretien"
        MANUAL = "MANUAL", "Saisie manuelle"

    vehicle = models.ForeignKey(
        "fleet.Vehicle",
        on_delete=models.PROTECT,
        related_name="odometer_readings",
        verbose_name="Camion"
    )

    reading_datetime = models.DateTimeField(
        verbose_name="Date et heure du relevé"
    )

    odometer_km = models.PositiveBigIntegerField(
        verbose_name="Kilométrage compteur (km)"
    )

    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        verbose_name="Origine du relevé"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Remarques"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "fleet_vehicle_odometer_reading"
        ordering = ["-reading_datetime"]
        indexes = [
            models.Index(
                fields=["vehicle", "reading_datetime"],
                name="fleet_odo_vehicle_date_idx"
            )
        ]
        verbose_name = "Relevé kilométrique"
        verbose_name_plural = "Relevés kilométriques"

    def clean(self):
        super().clean()

        if not self.vehicle_id or self.reading_datetime is None:
            return

        readings = VehicleOdometerReading.objects.filter(
            vehicle_id=self.vehicle_id
        ).exclude(pk=self.pk)

        previous_max = readings.filter(
            reading_datetime__lte=self.reading_datetime
        ).aggregate(value=Max("odometer_km"))["value"]

        next_min = readings.filter(
            reading_datetime__gte=self.reading_datetime
        ).aggregate(value=Min("odometer_km"))["value"]

        if previous_max is not None and self.odometer_km < previous_max:
            raise ValidationError({
                "odometer_km": (
                    f"Le kilométrage doit être supérieur ou égal "
                    f"à la dernière lecture précédente : {previous_max} km."
                )
            })

        if next_min is not None and self.odometer_km > next_min:
            raise ValidationError({
                "odometer_km": (
                    f"Le kilométrage ne peut pas dépasser "
                    f"la lecture suivante : {next_min} km."
                )
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.vehicle.registration_number} - "
            f"{self.odometer_km} km - "
            f"{self.reading_datetime:%d/%m/%Y}"
        )




class FuelRefill(models.Model):

    odometer_reading = models.OneToOneField(
        VehicleOdometerReading,
        on_delete=models.PROTECT,
        related_name="fuel_refill",
        verbose_name="Relevé kilométrique"
    )

    driver = models.ForeignKey(
        "fleet.Driver",
        on_delete=models.PROTECT,
        related_name="fuel_refills",
        null=True,
        blank=True,
        verbose_name="Chauffeur"
    )

    liters = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name="Quantité de gasoil (L)"
    )

    unit_price = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        verbose_name="Prix par litre (TND)"
    )

    supplier = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Station / Fournisseur"
    )

    invoice_number = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="N° facture / bon"
    )

    notes = models.TextField(
        blank=True,
        verbose_name="Observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def total_cost(self):
        return self.liters * self.unit_price

    class Meta:
        db_table = "fleet_fuel_refill"
        ordering = [
            "-odometer_reading__reading_datetime"
        ]
        verbose_name = "Ravitaillement carburant"
        verbose_name_plural = "Ravitaillements carburant"

    def __str__(self):
        return (
            f"{self.odometer_reading.vehicle.registration_number} - "
            f"{self.liters} L - "
            f"{self.odometer_reading.reading_datetime:%d/%m/%Y}"
        )

    def clean(self):
        super().clean()

        if self.odometer_reading_id:
            if self.odometer_reading.source != VehicleOdometerReading.Source.FUEL:
                raise ValidationError({
                    "odometer_reading": (
                        "Le relevé kilométrique doit avoir pour origine "
                        "Ravitaillement carburant."
                    )
                })

        if self.liters is not None and self.liters <= 0:
            raise ValidationError({
                "liters": "La quantité de gasoil doit être supérieure à zéro."
            })

        if self.unit_price is not None and self.unit_price <= 0:
            raise ValidationError({
                "unit_price": "Le prix par litre doit être supérieur à zéro."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)



class Trailer(models.Model):

    registration_number = models.CharField(
        max_length=30,
        unique=True,
        verbose_name="Matricule"
    )

    trailer_type = models.CharField(
        max_length=100,
        default="Plateau / Remorque",
        verbose_name="Type de remorque"
    )

    # Excel donne une fourchette de 4 à 6 essieux
    axle_count_min = models.PositiveSmallIntegerField(
        default=4,
        verbose_name="Nombre minimum d'essieux"
    )

    axle_count_max = models.PositiveSmallIntegerField(
        default=6,
        verbose_name="Nombre maximum d'essieux"
    )

    # Excel donne une fourchette de 8 à 12 pneus
    planned_tires_min = models.PositiveSmallIntegerField(
        default=8,
        verbose_name="Nombre minimum de pneus"
    )

    planned_tires_max = models.PositiveSmallIntegerField(
        default=12,
        verbose_name="Nombre maximum de pneus"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "fleet_trailer"
        verbose_name = "Remorque"
        verbose_name_plural = "Remorques"
        ordering = ["registration_number"]

    def __str__(self):
        return self.registration_number
