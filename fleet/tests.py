
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.core.exceptions import ValidationError
from django.utils import timezone

from fleet.models import (
    Vehicle,
    Driver,
    VehicleOdometerReading,
    FuelRefill,
)


class VehicleOdometerReadingTests(TestCase):

    def setUp(self):
        self.vehicle = Vehicle.objects.create(
            registration_number="TEST-ODO-001",
            vehicle_type="Camion poids lourd",
            axle_count=3,
        )

        self.other_vehicle = Vehicle.objects.create(
            registration_number="TEST-ODO-002",
            vehicle_type="Camion poids lourd",
            axle_count=3,
        )

        self.base_datetime = timezone.now().replace(
            second=0,
            microsecond=0,
        )

    def create_reading(self, vehicle, days, kilometers):
        return VehicleOdometerReading.objects.create(
            vehicle=vehicle,
            reading_datetime=self.base_datetime + timedelta(days=days),
            odometer_km=kilometers,
            source=VehicleOdometerReading.Source.MANUAL,
        )

    def test_first_odometer_reading_is_accepted(self):
        reading = self.create_reading(self.vehicle, 0, 100000)
        self.assertEqual(reading.odometer_km, 100000)

    def test_newer_reading_with_higher_kilometers_is_accepted(self):
        self.create_reading(self.vehicle, 0, 100000)
        reading = self.create_reading(self.vehicle, 5, 101000)
        self.assertEqual(reading.odometer_km, 101000)

    def test_newer_reading_with_lower_kilometers_is_rejected(self):
        self.create_reading(self.vehicle, 0, 100000)

        with self.assertRaises(ValidationError):
            self.create_reading(self.vehicle, 5, 99000)

    def test_older_reading_with_higher_kilometers_is_rejected(self):
        self.create_reading(self.vehicle, 5, 101000)

        with self.assertRaises(ValidationError):
            self.create_reading(self.vehicle, 0, 102000)

    def test_historical_reading_between_existing_readings_is_accepted(self):
        self.create_reading(self.vehicle, 0, 100000)
        self.create_reading(self.vehicle, 10, 102000)

        reading = self.create_reading(self.vehicle, 5, 101000)
        self.assertEqual(reading.odometer_km, 101000)

    def test_other_vehicle_readings_do_not_affect_validation(self):
        self.create_reading(self.vehicle, 0, 100000)
        self.create_reading(self.other_vehicle, 0, 200000)

        reading = self.create_reading(self.vehicle, 5, 101000)
        self.assertEqual(reading.odometer_km, 101000)


class FuelRefillTests(TestCase):

    def setUp(self):
        self.vehicle = Vehicle.objects.create(
            registration_number="TEST-FUEL-001",
            vehicle_type="Camion poids lourd",
            axle_count=3,
        )

        self.driver = Driver.objects.create(
            full_name="Test Chauffeur",
            phone="00000000",
        )

        self.reading = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=timezone.now(),
            odometer_km=150000,
            source=VehicleOdometerReading.Source.FUEL,
        )

    def create_refill(self, liters, unit_price, reading=None):
        refill = FuelRefill(
            odometer_reading=reading or self.reading,
            driver=self.driver,
            liters=Decimal(liters),
            unit_price=Decimal(unit_price),
        )
        refill.full_clean()
        refill.save()
        return refill

    def test_total_cost_is_calculated_correctly(self):
        refill = self.create_refill("100.00", "1.678")

        self.assertEqual(
            refill.total_cost,
            Decimal("167.80000"),
        )

    def test_zero_liters_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.create_refill("0.00", "1.678")

    def test_zero_unit_price_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.create_refill("100.00", "0.000")

    def test_manual_odometer_reading_is_rejected(self):
        manual_reading = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=timezone.now() + timedelta(minutes=5),
            odometer_km=150100,
            source=VehicleOdometerReading.Source.MANUAL,
        )

        with self.assertRaises(ValidationError):
            self.create_refill(
                "100.00",
                "1.678",
                reading=manual_reading,
            )


class FuelReportTests(TestCase):

    def setUp(self):
        self.vehicle = Vehicle.objects.create(
            registration_number="TEST-REPORT-001",
            vehicle_type="Camion poids lourd",
            axle_count=3,
        )

        self.other_vehicle = Vehicle.objects.create(
            registration_number="TEST-REPORT-002",
            vehicle_type="Camion poids lourd",
            axle_count=3,
        )

        self.driver = Driver.objects.create(
            full_name="Report Test Driver",
            phone="00000000",
        )

        self.base_datetime = timezone.make_aware(
            timezone.datetime(2026, 12, 10, 8, 0)
        )

    def create_refill(self, vehicle, days, kilometers, liters, price):
        reading = VehicleOdometerReading.objects.create(
            vehicle=vehicle,
            reading_datetime=self.base_datetime + timedelta(days=days),
            odometer_km=kilometers,
            source=VehicleOdometerReading.Source.FUEL,
        )

        return FuelRefill.objects.create(
            odometer_reading=reading,
            driver=self.driver,
            liters=Decimal(liters),
            unit_price=Decimal(price),
        )

    def test_report_totals_are_calculated_correctly(self):
        VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=self.base_datetime,
            odometer_km=100000,
            source=VehicleOdometerReading.Source.MANUAL,
        )
        self.create_refill(self.vehicle, 1, 100500, "120.00", "1.678")
        self.create_refill(self.vehicle, 2, 101300, "150.00", "1.678")
        self.create_refill(self.vehicle, 3, 102000, "100.00", "1.700")

        from fleet.services import get_fuel_report

        report = get_fuel_report()

        self.assertEqual(report["totals"]["refill_count"], 3)
        self.assertEqual(report["totals"]["total_liters"], Decimal("370.00"))
        self.assertEqual(report["totals"]["total_cost"], Decimal("623.06000"))
        self.assertEqual(report["totals"]["total_km"], 2000)

    def test_report_filters_by_date_range(self):
        self.create_refill(self.vehicle, 1, 100500, "120.00", "1.678")
        self.create_refill(self.vehicle, 2, 101300, "150.00", "1.678")
        self.create_refill(self.vehicle, 3, 102000, "100.00", "1.700")

        from fleet.services import get_fuel_report

        report = get_fuel_report(
            date_from=self.base_datetime.date() + timedelta(days=2),
            date_to=self.base_datetime.date() + timedelta(days=3),
        )

        self.assertEqual(report["totals"]["refill_count"], 2)
        self.assertEqual(report["totals"]["total_liters"], Decimal("250.00"))

    def test_report_filters_by_vehicle(self):
        self.create_refill(self.vehicle, 1, 100500, "120.00", "1.678")
        self.create_refill(self.other_vehicle, 1, 200500, "80.00", "1.700")

        from fleet.services import get_fuel_report

        report = get_fuel_report(vehicle_id=self.vehicle.id)

        self.assertEqual(report["totals"]["refill_count"], 1)
        self.assertEqual(report["totals"]["total_liters"], Decimal("120.00"))
        self.assertEqual(
            report["vehicles"][0]["registration_number"],
            "TEST-REPORT-001",
        )

    def test_first_distance_uses_reading_before_report_period(self):
        previous_reading = VehicleOdometerReading.objects.create(
            vehicle=self.vehicle,
            reading_datetime=self.base_datetime,
            odometer_km=100000,
            source=VehicleOdometerReading.Source.MANUAL,
        )

        self.create_refill(self.vehicle, 1, 100500, "120.00", "1.678")

        from fleet.services import get_fuel_report

        report = get_fuel_report(
            date_from=self.base_datetime.date() + timedelta(days=1),
            date_to=self.base_datetime.date() + timedelta(days=1),
        )

        self.assertEqual(report["totals"]["total_km"], 500)
        self.assertEqual(
            report["vehicles"][0]["details"][0]["odometer_start"],
            100000,
        )

    def test_empty_period_returns_zero_totals(self):
        from fleet.services import get_fuel_report

        report = get_fuel_report(
            date_from=self.base_datetime.date(),
            date_to=self.base_datetime.date(),
        )

        self.assertEqual(report["vehicles"], [])
        self.assertEqual(report["totals"]["refill_count"], 0)
        self.assertEqual(report["totals"]["total_liters"], Decimal("0.00"))
        self.assertEqual(report["totals"]["total_cost"], Decimal("0.00"))
        self.assertEqual(report["totals"]["total_km"], 0)

    def test_invalid_date_range_is_rejected(self):
        from fleet.services import get_fuel_report

        with self.assertRaises(ValueError):
            get_fuel_report(
                date_from=self.base_datetime.date() + timedelta(days=2),
                date_to=self.base_datetime.date() + timedelta(days=1),
            )
