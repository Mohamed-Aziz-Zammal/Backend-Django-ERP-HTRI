from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from accounts.testing import force_session
from core.roles import DISPATCHER, FLEET_MANAGER
from inventory.models import PurchaseLine, PurchaseReceipt
from maintenance.models import MaintenanceIntervention, MaintenanceSetting
from .models import Vehicle, VehicleOdometerReading


class CostTests(TestCase):
    url = "/api/v1/fleet-costs/?month=2026-12"
    base = "/api/v1/fleet-entries/"

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="DEMO-AZIZ-fleet",
                                                         email="DEMO-AZIZ-fleet@example.test")
        self.user.groups.add(Group.objects.get_or_create(name=FLEET_MANAGER)[0])
        force_session(self.client, self.user)
        self.vehicle = Vehicle.objects.create(registration_number="DEMO-AZIZ-TR", vehicle_type="DEMO-AZIZ-T")
        self.reading = dict(vehicle=self.vehicle.pk, at="2026-12-01T08:00", km=1000)

    def post(self, kind, status=201, **fields):
        response = self.client.post(self.base + kind + "/", fields, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:450])
        return response.json().get("id")

    def report(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_access(self):
        self.user.groups.set([Group.objects.get_or_create(name=DISPATCHER)[0]])
        for _ in range(2):
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.post("reading", 403, **self.reading)
            self.client.logout()
        self.assertFalse(VehicleOdometerReading.objects.exists())

    def test_month_boundaries_and_oil(self):
        self.assertEqual(self.client.get(self.url + "0").status_code, 400)
        for at in ("2026-11-30T23:00:00Z", "2026-12-31T23:00:00Z"):
            self.post("fuel", **dict(self.reading, at=at), liters="10.01", unit_price="2.525")
        self.post("road", vehicle=self.vehicle.pk, payment_date="2026-12-28", duration_months=3, amount="25.125")
        self.post("oil", **self.reading, reference="DEMO-AZIZ-O", description="DEMO-AZIZ-Oil",
                  amount="42.500", oil_type="DEMO-AZIZ-H", quantity_liters="12.34")
        data = self.report()
        self.assertEqual(data["totals"]["fuel"], "25.275")
        self.assertEqual(data["totals"]["total"], "92.900")
        self.assertEqual(data["alerts"][0]["due"], 21000)
        self.assertFalse(MaintenanceSetting.objects.exists())
        MaintenanceIntervention.objects.update(status="CANCELLED")
        self.assertEqual(self.report()["totals"]["maintenance"], "0.000")

    def test_invoice_and_partial_stock(self):
        supplier = self.post("supplier", code="DEMO-AZIZ-S", name="DEMO-AZIZ-V")
        unit = self.post("unit", code="DEMO-AZIZ-", name="DEMO-AZIZ-Unit")
        category = self.post("category", name="DEMO-AZIZ-Parts")
        article = self.post("article", reference="DEMO-AZIZ-A", name="DEMO-AZIZ-Part", category=category, unit=unit)
        invoice = dict(supplier=supplier, invoice_number="DEMO-AZIZ-I", invoice_date="2026-12-25", lines=[
            dict(article=article, quantity="5", unit_price="2.555"),
            dict(vehicle=self.vehicle.pk, quantity="1", unit_price="42", description="DEMO-AZIZ-direct"),
        ])
        self.post("invoice", **invoice)
        self.post("invoice", 400, **invoice)
        data = self.report()
        self.assertEqual(data["totals"]["stock"], "12.775")
        self.assertEqual(data["totals"]["total"], "42.000")
        self.assertEqual(data["stock"][0]["quantity"], "0.000")
        line = data["deliveries"][0]["id"]
        self.post("receipt", line=line, receipt_number="DEMO-AZIZ-R", receipt_date="2026-12-26", quantity="3")
        self.post("receipt", 400, line=line, receipt_number="DEMO-AZIZ-X", receipt_date="2026-12-27", quantity="3")
        self.assertEqual(PurchaseReceipt.objects.count(), 1)
        self.post("withdrawal", 400, article=article, quantity="4", notes="DEMO-AZIZ-extra")
        self.post("withdrawal", article=article, quantity="2", notes="DEMO-AZIZ-repair")
        self.post("repair", **self.reading, reference="DEMO-AZIZ-J", description="DEMO-AZIZ-Service", amount="50")
        PurchaseLine.objects.filter(line_type="DIRECT").update(intervention=MaintenanceIntervention.objects.get())
        data = self.report()
        self.assertEqual(data["totals"]["total"], "50.000")
        self.assertEqual(data["stock"][0]["quantity"], "1.000")
        self.assertEqual(data["deliveries"][0]["remaining"], "2.000")

    def test_tires_and_odometer_rollback(self):
        size = self.post("size", name="DEMO-AZIZ-Size", max_km=50000)
        tire = self.post("tire", tire_type=size, inventory_code="DEMO-AZIZ-P")
        fit = self.post("install", **self.reading, tire=tire, position="AV_GAUCHE")
        self.post("install", 400, **self.reading, tire=tire, position="AV_DROITE")
        self.assertEqual(VehicleOdometerReading.objects.count(), 1)
        self.post("reading", **dict(self.reading, km=1500, at="2026-12-02T12:00"))
        self.assertEqual(self.report()["tires"][0]["used"], 500)
        self.post("remove", **dict(self.reading, km=1600, at="2026-12-03T12:00"),
                  installation=fit, removal_reason="DEMO-AZIZ-reason")
        self.assertFalse(self.report()["tires"])
        self.assertEqual([r["action"] for r in self.report()["tire_events"]], ["Démontage", "Montage"])

    def test_invoice_rounding_and_empty_month(self):
        supplier = self.post("supplier", code="DEMO-AZIZ-2", name="DEMO-AZIZ-Vendor")
        self.assertEqual(self.report()["totals"]["total"], "0.000")
        self.post("invoice", supplier=supplier, invoice_number="DEMO-AZIZ-2", invoice_date="2026-12-31",
                  lines=[dict(vehicle=self.vehicle.pk, quantity="1.500", unit_price="2.555",
                              description="DEMO-AZIZ-Direct")])
        self.assertEqual(self.report()["totals"]["total"], "3.833")
