from datetime import date
from decimal import Decimal


from accounts.testing import force_session
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from .models import RoadTollPayment, Vehicle, add_months

from fleet.services import (
    get_road_toll_attention_list,
    get_road_toll_overview,
    get_road_toll_status,
)

from datetime import timedelta
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone


class AddMonthsTests(SimpleTestCase):

    def test_normal_day(self):
        self.assertEqual(add_months(date(2026, 12, 14)), date(2027, 1, 14))

    def test_end_of_month_clamped(self):
        self.assertEqual(add_months(date(2027, 1, 31)), date(2027, 2, 28))
        self.assertEqual(add_months(date(2027, 3, 31)), date(2027, 4, 30))

    def test_leap_year(self):
        self.assertEqual(add_months(date(2028, 1, 31)), date(2028, 2, 29))

    def test_year_rollover(self):
        self.assertEqual(add_months(date(2026, 12, 31)), date(2027, 1, 31))


class RoadTollPaymentTests(TestCase):
    def setUp(self):
        self.vehicle = Vehicle.objects.create(
            registration_number="DEMO-AZIZ-TOLL-01",
            vehicle_type="Test",
        )

    def make(self, payment_date, amount="100.000"):
        return RoadTollPayment.objects.create(
            vehicle=self.vehicle,
            payment_date=payment_date,
            amount=Decimal(amount),
        )

    def test_dates_computed_on_save(self):
        p = self.make(date(2026, 12, 14))
        self.assertEqual(p.valid_from, date(2026, 12, 14))
        self.assertEqual(p.valid_until, date(2027, 1, 14))
        self.assertEqual(p.alert_start_date, date(2027, 1, 9))

    def test_status_valid_warning_expired(self):
        p = self.make(date(2026, 12, 14))
        S = RoadTollPayment.Status
        self.assertEqual(p.get_status(date(2027, 1, 8)), S.VALID)
        self.assertEqual(p.get_status(date(2027, 1, 9)), S.EXPIRING_SOON)
        self.assertEqual(p.get_status(date(2027, 1, 14)), S.EXPIRING_SOON)
        self.assertEqual(p.get_status(date(2027, 1, 15)), S.EXPIRED)

    def test_history_is_kept(self):
        self.make(date(2026, 11, 14), "90.000")
        self.make(date(2026, 12, 14), "100.000")
        self.assertEqual(self.vehicle.road_toll_payments.count(), 2)

    def test_amount_must_be_positive(self):
        p = RoadTollPayment(
            vehicle=self.vehicle,
            payment_date=date(2026, 12, 14),
            amount=Decimal("0"),
        )
        with self.assertRaises(ValidationError):
            p.full_clean()

class RoadTollStatusTests(TestCase):

    def setUp(self):
        self.vehicle = Vehicle.objects.create(
            registration_number="TEST-TOLL-STATUS-01",
            vehicle_type="Test",
        )
        self.S = RoadTollPayment.Status

    def pay(self, payment_date, vehicle=None):
        return RoadTollPayment.objects.create(
            vehicle=vehicle or self.vehicle,
            payment_date=payment_date,
            amount=Decimal("100.000"),
        )

    def test_no_payment(self):
        result = get_road_toll_status(self.vehicle, today=date(2026, 12, 20))
        self.assertEqual(result["status"], self.S.NO_PAYMENT)
        self.assertIsNone(result["last_payment"])
        self.assertIsNone(result["days_remaining"])

    def test_valid(self):
        self.pay(date(2026, 12, 14))
        result = get_road_toll_status(self.vehicle, today=date(2026, 12, 20))
        self.assertEqual(result["status"], self.S.VALID)
        self.assertEqual(result["days_remaining"], 25)

    def test_expiring_soon_from_alert_date_until_last_day(self):
        self.pay(date(2026, 12, 14))
        first = get_road_toll_status(self.vehicle, today=date(2027, 1, 9))
        last = get_road_toll_status(self.vehicle, today=date(2027, 1, 14))
        self.assertEqual(first["status"], self.S.EXPIRING_SOON)
        self.assertEqual(first["days_remaining"], 5)
        self.assertEqual(last["status"], self.S.EXPIRING_SOON)
        self.assertEqual(last["days_remaining"], 0)

    def test_expired_the_day_after_valid_until(self):
        self.pay(date(2026, 12, 14))
        result = get_road_toll_status(self.vehicle, today=date(2027, 1, 15))
        self.assertEqual(result["status"], self.S.EXPIRED)
        self.assertEqual(result["days_remaining"], -1)

    def test_early_renewal_uses_latest_valid_until(self):
        self.pay(date(2026, 12, 14))
        second = self.pay(date(2027, 1, 5))
        result = get_road_toll_status(self.vehicle, today=date(2027, 1, 10))
        self.assertEqual(result["last_payment"], second)
        self.assertEqual(result["status"], self.S.VALID)

    def test_future_payment_only_is_ignored(self):
        self.pay(date(2027, 1, 31))
        result = get_road_toll_status(self.vehicle, today=date(2026, 12, 20))
        self.assertEqual(result["status"], self.S.NO_PAYMENT)

    def test_future_payment_does_not_replace_current_one(self):
        current = self.pay(date(2026, 12, 14))
        self.pay(date(2027, 1, 31))
        result = get_road_toll_status(self.vehicle, today=date(2027, 1, 10))
        self.assertEqual(result["last_payment"], current)
        self.assertEqual(result["status"], self.S.EXPIRING_SOON)


class RoadTollAttentionListTests(TestCase):

    def setUp(self):
        self.today = date(2027, 1, 10)
        self.S = RoadTollPayment.Status

        self.valid = self.make_vehicle("TEST-A-VALID", date(2027, 1, 5))
        self.soon = self.make_vehicle("TEST-B-SOON", date(2026, 12, 14))
        self.expired = self.make_vehicle("TEST-C-EXPIRED", date(2026, 11, 1))
        self.none = self.make_vehicle("TEST-D-NONE", None)

    def make_vehicle(self, registration_number, payment_date):
        vehicle = Vehicle.objects.create(
            registration_number=registration_number,
            vehicle_type="Test",
        )
        if payment_date:
            RoadTollPayment.objects.create(
                vehicle=vehicle,
                payment_date=payment_date,
                amount=Decimal("100.000"),
            )
        return vehicle

    def test_overview_has_one_row_per_vehicle(self):
        rows = get_road_toll_overview(today=self.today)
        self.assertEqual(len(rows), 4)

    def test_attention_list_is_sorted_by_urgency(self):
        rows = get_road_toll_attention_list(today=self.today)
        self.assertEqual(
            [row["registration_number"] for row in rows],
            ["TEST-C-EXPIRED", "TEST-B-SOON", "TEST-D-NONE"],
        )
        self.assertEqual(rows[0]["days_remaining"], -40)
        self.assertEqual(rows[1]["days_remaining"], 4)

    def test_attention_list_can_exclude_vehicles_without_payment(self):
        rows = get_road_toll_attention_list(
            today=self.today,
            include_no_payment=False,
        )
        self.assertEqual(
            [row["registration_number"] for row in rows],
            ["TEST-C-EXPIRED", "TEST-B-SOON"],
        )

class VehicleAdminRoadTollTests(TestCase):

    def setUp(self):
        self.admin_user = get_user_model().objects.create_superuser(
            username="toll-admin",
            email="toll-admin@example.com",
            password="not-a-real-password",
        )
        force_session(self.client, self.admin_user)

        today = timezone.localdate()

        self.expired = self.make_vehicle(
            "TEST-ADM-EXPIRED", today - timedelta(days=60)
        )
        self.valid = self.make_vehicle("TEST-ADM-VALID", today)
        self.none = self.make_vehicle("TEST-ADM-NONE", None)

        self.url = reverse("admin:fleet_vehicle_changelist")

    def make_vehicle(self, registration_number, payment_date):
        vehicle = Vehicle.objects.create(
            registration_number=registration_number,
            vehicle_type="Test",
        )
        if payment_date:
            RoadTollPayment.objects.create(
                vehicle=vehicle,
                payment_date=payment_date,
                amount=Decimal("100.000"),
            )
        return vehicle

    def test_changelist_loads_with_status_column(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "TEST-ADM-EXPIRED")
        self.assertContains(response, "TEST-ADM-VALID")
        self.assertContains(response, "TEST-ADM-NONE")

    def test_filter_expired_only(self):
        response = self.client.get(self.url, {"road_toll": "EXPIRED"})
        self.assertContains(response, "TEST-ADM-EXPIRED")
        self.assertNotContains(response, "TEST-ADM-VALID")
        self.assertNotContains(response, "TEST-ADM-NONE")

    def test_filter_attention_excludes_valid(self):
        response = self.client.get(self.url, {"road_toll": "ATTENTION"})
        self.assertContains(response, "TEST-ADM-EXPIRED")
        self.assertContains(response, "TEST-ADM-NONE")
        self.assertNotContains(response, "TEST-ADM-VALID")