from datetime import date, datetime, timedelta
from decimal import Decimal

from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER

from .models import Driver, FuelRefill, RoadTollPayment, Vehicle, VehicleOdometerReading


class FleetMonitoringTests(TestCase):
    readings = "/api/v1/odometer-readings/"
    refills = "/api/v1/fuel-refills/"
    payments = "/api/v1/road-toll-payments/"
    attention = "/api/v1/road-toll-attention/"
    report = "/api/v1/full-tank-consumption/"

    @classmethod
    def refill(cls, vehicle, day, km, liters="10.01", full=True, driver=None):
        reading = VehicleOdometerReading.objects.create(
            vehicle=vehicle, odometer_km=km, source=VehicleOdometerReading.Source.FUEL,
            reading_datetime=timezone.make_aware(datetime(2026, 1, day, 9)),
        )
        return FuelRefill.objects.create(
            odometer_reading=reading, driver=driver, liters=Decimal(liters),
            unit_price=Decimal("2.525"), is_full_tank=full,
        )

    @staticmethod
    def vehicle(number):
        return Vehicle.objects.create(
            registration_number=f"DEMO-AZIZ-{number:02d}", vehicle_type="Tracteur"
        )

    @staticmethod
    def payment(vehicle, day):
        return RoadTollPayment.objects.create(
            vehicle=vehicle, payment_date=day, amount=Decimal("150.125")
        )

    @classmethod
    def setUpTestData(cls):
        cls.truck = cls.vehicle(1)
        cls.driver = Driver.objects.create(full_name="DEMO-AZIZ-Chauffeur")
        cls.fuel = cls.refill(cls.truck, 1, 1000, driver=cls.driver)
        cls.reading = cls.fuel.odometer_reading
        cls.toll = cls.payment(cls.truck, date(2020, 1, 1))
        cls.details = {
            cls.readings: f"{cls.readings}{cls.reading.pk}/",
            cls.refills: f"{cls.refills}{cls.fuel.pk}/",
            cls.payments: f"{cls.payments}{cls.toll.pk}/",
        }

    def login(self, role=FLEET_MANAGER, superuser=False):
        name = "admin" if superuser else (role or "user")
        user = get_user_model().objects.create_user(
            email=f"DEMO-AZIZ-monitor-{name}@example.test",
            username=f"DEMO-AZIZ-{name}", is_superuser=superuser
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def get(self, url, **params):
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_access_and_read_only(self):
        urls = [*self.details, *self.details.values(), self.attention, self.report]
        for role in ("anonymous", None, DATA_ENTRY, PLANNER, DISPATCHER, FLEET_MANAGER, "admin"):
            if role == "admin":
                self.login(None, superuser=True)
            elif role != "anonymous":
                self.login(role)
            status = 200 if role in (FLEET_MANAGER, "admin") else 403
            for url in urls:
                with self.subTest(role=role, url=url):
                    self.assertEqual(self.client.get(url).status_code, status)
                    if status == 200:
                        self.assertEqual(self.client.post(url, {}).status_code, 405)

    def test_detail_fields_and_decimal_precision(self):
        self.login()
        common = {"vehicle": self.truck.pk, "vehicle_registration": self.truck.registration_number}
        reading = {
            **common, "reading_datetime": self.reading.reading_datetime.isoformat(),
            "odometer_km": 1000, "notes": "",
        }
        self.assertEqual(self.get(self.details[self.readings]), {
            **reading, "id": self.reading.pk, "source": "FUEL",
            "source_label": "Ravitaillement carburant",
            "created_at": timezone.localtime(self.reading.created_at).isoformat(),
        })
        self.assertEqual(self.get(self.details[self.refills]), {
            **reading, "id": self.fuel.pk, "odometer_reading": self.reading.pk,
            "driver": self.driver.pk, "driver_name": self.driver.full_name,
            "liters": "10.01", "unit_price": "2.525", "total_cost": "25.27525",
            "is_full_tank": True, "supplier": "", "invoice_number": "",
            "created_at": timezone.localtime(self.fuel.created_at).isoformat(),
        })
        self.assertEqual(self.get(self.details[self.payments]), {
            **common, "id": self.toll.pk, "payment_date": "2020-01-01",
            "amount": "150.125", "duration_months": 1, "valid_from": "2020-01-01",
            "valid_until": "2020-02-01", "reference": "", "notes": "",
            "created_at": timezone.localtime(self.toll.created_at).isoformat(),
        })

    def test_ordering_and_nullable_driver(self):
        self.login()
        fuel = self.refill(self.truck, 2, 1100)
        payment = self.payment(self.truck, date(2021, 1, 1))
        for url, latest, first in (
            (self.readings, fuel.odometer_reading, self.reading),
            (self.refills, fuel, self.fuel),
            (self.payments, payment, self.toll),
        ):
            rows = self.get(url)["results"]
            self.assertEqual([row["id"] for row in rows], [latest.pk, first.pk])
            if url == self.refills:
                self.assertIsNone(rows[0]["driver"])
                self.assertIsNone(rows[0]["driver_name"])

    def test_attention_excludes_future_payments_and_valid_vehicles(self):
        self.login()
        today = timezone.localdate()
        future = today + timedelta(days=10)
        self.payment(self.truck, future)
        unpaid = self.vehicle(2)
        self.payment(unpaid, future)
        self.payment(self.vehicle(3), today)
        for row in self.get(self.payments)["results"]:
            self.assertNotIn("status", row)
            self.assertNotIn("status_label", row)
        rows = self.get(self.attention)["results"]
        self.assertEqual([row["status"] for row in rows], ["EXPIRED", "NO_PAYMENT"])
        self.assertEqual(rows[0]["last_payment_id"], self.toll.pk)
        self.assertEqual(rows[1], {
            "vehicle_id": unpaid.pk, "registration_number": unpaid.registration_number,
            "status": "NO_PAYMENT", "status_label": "Aucun paiement",
            "last_payment_id": None, "valid_until": None, "alert_start_date": None,
            "days_remaining": None,
        })

    def test_expiring_payment(self):
        self.login()
        payment = self.payment(self.truck, timezone.localdate() - timedelta(days=27))
        row, = self.get(self.attention)["results"]
        self.assertEqual(row["status"], "EXPIRING_SOON")
        self.assertEqual(row["valid_until"], payment.valid_until.isoformat())
        self.assertEqual(row["alert_start_date"], payment.alert_start_date.isoformat())

    def test_unfiltered_report_for_two_vehicles(self):
        self.login()
        other = self.vehicle(2)
        self.refill(self.truck, 2, 1100, "10.00")
        self.refill(other, 1, 500)
        self.refill(other, 3, 700, "35.00")
        report = self.get(self.report)
        self.assertIsNone(report["date_from"])
        self.assertIsNone(report["date_to"])
        self.assertEqual([v["vehicle_id"] for v in report["vehicles"]], [self.truck.pk, other.pk])
        self.assertEqual(report["totals"], {
            "completed_cycles": 2, "total_liters": "45.00", "total_km": 300,
            "average_consumption_l_per_100km": "15.00",
        })
        filtered = self.get(self.report, vehicle_id=other.pk)
        self.assertEqual(filtered["vehicles"], report["vehicles"][1:])
        self.assertEqual(self.get(self.report, date_from="2026-01-03"), {
            **filtered, "date_from": "2026-01-03",
        })
        self.assertEqual(self.get(self.report, date_to="2026-01-02")["vehicles"], report["vehicles"][:1])

    def test_closing_date_and_partial_refills(self):
        self.login()
        self.refill(self.truck, 2, 1400, "35.00", full=False)
        end = self.refill(self.truck, 3, 2000, "65.00")
        day = "2026-01-03"
        report = self.get(self.report, date_from=day, date_to=day, vehicle_id=self.truck.pk)
        self.assertEqual(report, {
            "date_from": day, "date_to": day,
            "vehicles": [{
                "vehicle_id": self.truck.pk, "registration_number": self.truck.registration_number,
                "cycles": [{
                    "start_date": self.reading.reading_datetime.isoformat(),
                    "end_date": end.odometer_reading.reading_datetime.isoformat(),
                    "odometer_start": 1000, "odometer_end": 2000, "kilometers": 1000,
                    "refill_count": 2, "total_liters": "100.00",
                    "consumption_l_per_100km": "10.00", "status": "COMPLETED",
                }],
            }],
            "totals": {
                "completed_cycles": 1, "total_liters": "100.00", "total_km": 1000,
                "average_consumption_l_per_100km": "10.00",
            },
        })

    def test_empty_and_invalid_distance(self):
        self.login()
        empty = self.get(self.report, vehicle_id=2**63 - 1)
        self.assertEqual(empty["vehicles"], [])
        self.assertEqual(empty["totals"], {
            "completed_cycles": 0, "total_liters": "0.00", "total_km": 0,
            "average_consumption_l_per_100km": None,
        })
        self.refill(self.truck, 2, 1000)
        report = self.get(self.report)
        cycle = report["vehicles"][0]["cycles"][0]
        self.assertEqual(cycle["status"], "INVALID_DISTANCE")
        self.assertIsNone(cycle["consumption_l_per_100km"])
        self.assertEqual(report["totals"], empty["totals"])

    def test_invalid_filters(self):
        self.login()
        dates = ["", "2026-02-30", "01/02/2026", "20260101", "2026-1-1"]
        invalid = {
            "date_from": dates, "date_to": dates,
            "vehicle_id": ["", "abc", "0", "-1", "1.0", "1.5", str(2**63), "9" * 100],
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.client.get(self.report, {field: value})
                    self.assertEqual(response.status_code, 400)
                    self.assertTrue(response.json()[field])

    def test_reversed_dates(self):
        self.login()
        response = self.client.get(self.report, {"date_from": "2026-01-02", "date_to": "2026-01-01"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {
            "non_field_errors": ["La date de début doit être antérieure ou égale à la date de fin."]
        })

    def test_list_query_counts(self):
        self.login()
        for size in (1, 10):
            if size == 10:
                for number in range(2, 11):
                    truck = self.vehicle(number)
                    self.refill(truck, 1, 1000, driver=self.driver)
                    self.payment(truck, date(2020, 1, 1))
            for url in (*self.details, self.attention):
                with self.subTest(url=url, rows=size):
                    with self.assertNumQueries(6):  # Includes one session authority lookup.
                        data = self.get(url)
                    self.assertEqual(len(data["results"]), size)

    def test_report_query_count(self):
        self.login()
        for day in range(2, 12):
            self.refill(self.truck, day, 1000 + day)
            if day in (2, 11):
                with self.assertNumQueries(5):
                    report = self.get(self.report, vehicle_id=self.truck.pk)
                self.assertEqual(len(report["vehicles"][0]["cycles"]), day - 1)
