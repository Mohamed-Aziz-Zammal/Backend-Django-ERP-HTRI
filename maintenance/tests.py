
from datetime import timedelta

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.core.exceptions import ValidationError

from fleet.models import Vehicle, VehicleOdometerReading
from maintenance.models import (
    Tire,
    TireType,
    TireInstallation,
    TireInspection,
)
from maintenance.services import install_tire, remove_tire


class TireInstallationServiceTests(TestCase):

    def setUp(self):
        self.vehicle = Vehicle.objects.create(
            registration_number="TEST-TRUCK-001",
            vehicle_type="Camion poids lourd",
            axle_count=3
        )

        self.vehicle2 = Vehicle.objects.create(
            registration_number="TEST-TRUCK-002",
            vehicle_type="Camion poids lourd",
            axle_count=3
        )

        self.tire_type = TireType.objects.create(
            name="TEST-TYPE",
            max_km=100000
        )

        self.tire1 = Tire.objects.create(
            inventory_code="TEST-TIRE-001",
            tire_type=self.tire_type
        )

        self.tire2 = Tire.objects.create(
            inventory_code="TEST-TIRE-002",
            tire_type=self.tire_type
        )

        now = timezone.now()

        self.reading1 = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=now,
            odometer_km=100000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.reading2 = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=now + timedelta(days=10),
            odometer_km=110000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.reading_wrong_vehicle = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle2,
            reading_datetime=now,
            odometer_km=50000,
            source=VehicleOdometerReading.Source.MANUAL
        )

    def test_successful_installation(self):
        installation = install_tire(
            tire=self.tire1,
            vehicle=self.vehicle,
            position=TireInstallation.Position.AV_GAUCHE,
            installed_reading=self.reading1
        )

        self.assertIsNotNone(installation.pk)
        self.assertIsNone(installation.removed_reading)

    def test_same_tire_cannot_be_installed_twice(self):
        install_tire(
            self.tire1,
            self.vehicle,
            TireInstallation.Position.AV_GAUCHE,
            self.reading1
        )

        with self.assertRaises(ValidationError):
            install_tire(
                self.tire1,
                self.vehicle,
                TireInstallation.Position.AV_DROITE,
                self.reading1
            )

    def test_same_position_cannot_have_two_tires(self):
        install_tire(
            self.tire1,
            self.vehicle,
            TireInstallation.Position.AV_GAUCHE,
            self.reading1
        )

        with self.assertRaises(ValidationError):
            install_tire(
                self.tire2,
                self.vehicle,
                TireInstallation.Position.AV_GAUCHE,
                self.reading1
            )

    def test_reading_from_another_vehicle_is_rejected(self):
        with self.assertRaises(ValidationError):
            install_tire(
                self.tire1,
                self.vehicle,
                TireInstallation.Position.AV_GAUCHE,
                self.reading_wrong_vehicle
            )

    def test_reading_with_lower_odometer_is_rejected(self):
        with self.assertRaises(ValidationError):
            VehicleOdometerReading.objects.create(
                vehicle=self.vehicle,
                reading_datetime=timezone.now() + timedelta(days=20),
                odometer_km=90000,
                source=VehicleOdometerReading.Source.MANUAL
            )

    def test_reading_with_inconsistent_date_is_rejected(self):
        with self.assertRaises(ValidationError):
            VehicleOdometerReading.objects.create(
                vehicle=self.vehicle,
                reading_datetime=timezone.now() - timedelta(days=1),
                odometer_km=120000,
                source=VehicleOdometerReading.Source.MANUAL
            )

    def test_successful_removal(self):
        installation = install_tire(
            self.tire1,
            self.vehicle,
            TireInstallation.Position.AV_GAUCHE,
            self.reading1
        )

        removed = remove_tire(
            installation,
            self.reading2,
            "Usure normale"
        )

        self.assertEqual(
            removed.removed_reading_id,
            self.reading2.pk
        )

    def test_removed_tire_cannot_be_removed_again(self):
        installation = install_tire(
            self.tire1,
            self.vehicle,
            TireInstallation.Position.AV_GAUCHE,
            self.reading1
        )

        remove_tire(installation, self.reading2)

        with self.assertRaises(ValidationError):
            remove_tire(installation, self.reading2)

    def test_removal_reading_from_another_vehicle_is_rejected(self):
        installation = install_tire(
            self.tire1,
            self.vehicle,
            TireInstallation.Position.AV_GAUCHE,
            self.reading1
        )

        with self.assertRaises(ValidationError):
            remove_tire(
                installation,
                self.reading_wrong_vehicle,
                "Mauvais camion"
            )


class TireInspectionTests(TestCase):

    def setUp(self):
        self.User = get_user_model()

        self.user = self.User.objects.create_user(
            username="test_inspector",
            password="test-password"
        )

        self.vehicle = Vehicle.objects.create(
            registration_number="TEST-INSPECTION-001",
            vehicle_type="Camion poids lourd",
            axle_count=3
        )

        self.vehicle2 = Vehicle.objects.create(
            registration_number="TEST-INSPECTION-002",
            vehicle_type="Camion poids lourd",
            axle_count=3
        )

        self.tire_type = TireType.objects.create(
            name="TEST-INSPECTION-TYPE",
            max_km=80000
        )

        self.tire = Tire.objects.create(
            inventory_code="TEST-INSPECTION-TIRE-001",
            tire_type=self.tire_type
        )

        now = timezone.now()

        self.reading_before = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=now - timedelta(days=10),
            odometer_km=90000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.installation_reading = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=now,
            odometer_km=100000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.reading_after = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=now + timedelta(days=10),
            odometer_km=110000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.reading_after_removal = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=now + timedelta(days=20),
            odometer_km=120000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.wrong_vehicle_reading = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle2,
            reading_datetime=now,
            odometer_km=50000,
            source=VehicleOdometerReading.Source.MANUAL
        )

        self.installation = install_tire(
            tire=self.tire,
            vehicle=self.vehicle,
            position=TireInstallation.Position.AV_GAUCHE,
            installed_reading=self.installation_reading
        )

    def test_successful_inspection(self):
        inspection = TireInspection.objects.create(
            installation=self.installation,
            odometer_reading=self.reading_after,
            inspected_by=self.user,
            result=TireInspection.Result.BON_ETAT,
            notes="Contrôle normal"
        )

        self.assertIsNotNone(inspection.pk)
        self.assertEqual(inspection.inspected_by, self.user)
        self.assertEqual(
            inspection.get_result_display(),
            "Bon état"
        )

    def test_inspection_reading_from_another_vehicle_is_rejected(self):
        with self.assertRaises(ValidationError):
            TireInspection.objects.create(
                installation=self.installation,
                odometer_reading=self.wrong_vehicle_reading,
                inspected_by=self.user,
                result=TireInspection.Result.BON_ETAT
            )

    def test_inspection_before_installation_is_rejected(self):
        with self.assertRaises(ValidationError):
            TireInspection.objects.create(
                installation=self.installation,
                odometer_reading=self.reading_before,
                inspected_by=self.user,
                result=TireInspection.Result.BON_ETAT
            )

    def test_inspection_after_removal_is_rejected(self):
        self.installation = remove_tire(
            self.installation,
            self.reading_after,
            "Test removal"
        )

        with self.assertRaises(ValidationError):
            TireInspection.objects.create(
                installation=self.installation,
                odometer_reading=self.reading_after_removal,
                inspected_by=self.user,
                result=TireInspection.Result.BON_ETAT
            )

    def test_inspection_with_lower_odometer_is_rejected(self):
        invalid_reading = VehicleOdometerReading.objects.bulk_create([
            VehicleOdometerReading(
                vehicle=self.vehicle,
                reading_datetime=timezone.now() + timedelta(days=5),
                odometer_km=95000,
                source=VehicleOdometerReading.Source.MANUAL
            )
        ])[0]

        with self.assertRaises(ValidationError):
            TireInspection.objects.create(
                installation=self.installation,
                odometer_reading=invalid_reading,
                inspected_by=self.user,
                result=TireInspection.Result.BON_ETAT
            )

    def test_duplicate_inspection_is_rejected(self):
        TireInspection.objects.create(
            installation=self.installation,
            odometer_reading=self.reading_after,
            inspected_by=self.user,
            result=TireInspection.Result.BON_ETAT
        )

        with self.assertRaises(ValidationError):
            TireInspection.objects.create(
                installation=self.installation,
                odometer_reading=self.reading_after,
                inspected_by=self.user,
                result=TireInspection.Result.REPARABLE
            )
