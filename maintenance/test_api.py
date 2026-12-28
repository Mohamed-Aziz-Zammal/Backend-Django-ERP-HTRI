from contextlib import ExitStack
from datetime import timedelta
from decimal import Decimal
from unittest.mock import PropertyMock, patch

from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER
from fleet.models import Trailer, Vehicle, VehicleOdometerReading

from .models import (
    MaintenanceCategory, MaintenanceCostLine, MaintenanceIntervention, MaintenanceSetting,
    OilChange, Tire, TireInspection, TireInstallation, TireType,
)
from .services import install_tire, remove_tire


def timestamp(value):
    return timezone.localtime(value).isoformat()


class MaintenanceReadApiTests(TestCase):
    @classmethod
    def create_records(cls, number):
        prefix = f"DEMO-AZIZ-{number:02d}"
        truck = Vehicle.objects.create(registration_number=prefix, vehicle_type="Tracteur")
        reading = VehicleOdometerReading.objects.create(
            vehicle=truck, reading_datetime=timezone.now(), odometer_km=1000,
            source=VehicleOdometerReading.Source.MAINTENANCE,
        )
        job = MaintenanceIntervention.objects.create(
            reference=prefix, vehicle=truck, category=cls.category, odometer_km=1000,
            intervention_date=timezone.localdate(), description=f"{prefix}-Entretien",
        )
        job.cost_lines.create(
            cost_type="PART", description=f"{prefix}-Filtre",
            quantity=Decimal("2.000"), unit_price=Decimal("25.500"),
        )
        job.cost_lines.create(
            cost_type="SERVICE", description=f"{prefix}-Service", amount=Decimal("15.125")
        )
        tire = Tire.objects.create(inventory_code=prefix, tire_type=cls.kind)
        installation = install_tire(tire, truck, TireInstallation.Position.AV_GAUCHE, reading)
        inspection = TireInspection.objects.create(
            installation=installation, odometer_reading=reading,
            inspected_by=cls.inspector, result=TireInspection.Result.BON_ETAT,
        )
        oil = OilChange.objects.create(intervention=job, vehicle=truck, odometer_reading=reading)
        return {
            "maintenance-interventions": job, "tires": tire, "tire-installations": installation,
            "tire-inspections": inspection, "oil-changes": oil,
        }

    @classmethod
    def setUpTestData(cls):
        cls.category = MaintenanceCategory.objects.create(name="DEMO-AZIZ-Entretien")
        cls.kind = TireType.objects.create(name="DEMO-AZIZ-Type")
        cls.inspector = get_user_model().objects.create_user(
            username="DEMO-AZIZ-inspector",
            email="DEMO-AZIZ-maint-inspector@example.test",
        )
        cls.records = cls.create_records(1)

    def login(self, role=FLEET_MANAGER, superuser=False):
        name = "admin" if superuser else (role or "user")
        user = get_user_model().objects.create_user(
            username=f"DEMO-AZIZ-{name}",
            email=f"DEMO-AZIZ-maint-{name}@example.test",
            is_superuser=superuser,
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def urls(self):
        for name, obj in self.records.items():
            yield f"/api/v1/{name}/"
            yield f"/api/v1/{name}/{obj.pk}/"

    def test_access_and_post(self):
        for role in ("anonymous", None, DATA_ENTRY, PLANNER, DISPATCHER, FLEET_MANAGER, "admin"):
            if role == "admin":
                self.login(None, superuser=True)
            elif role != "anonymous":
                self.login(role)
            expected = 200 if role in (FLEET_MANAGER, "admin") else 403
            for url in self.urls():
                with self.subTest(role=role, url=url):
                    self.assertEqual(self.client.get(url).status_code, expected)
                    if expected == 200:
                        self.assertEqual(self.client.post(url, {}).status_code, 405)
        for obj in self.records.values():
            self.assertEqual(type(obj).objects.count(), 1)
        self.assertEqual(MaintenanceCostLine.objects.count(), 2)

    def test_get_only_reads_stored_data(self):
        self.login()
        self.assertFalse(MaintenanceSetting.objects.exists())
        with ExitStack() as stack:
            stack.enter_context(patch.object(MaintenanceSetting, "get_solo", side_effect=AssertionError))
            for field in ("current_reading", "kilometers_used", "usage_percentage", "remaining_km", "status"):
                stack.enter_context(patch.object(
                    TireInstallation, field, new_callable=PropertyMock, side_effect=AssertionError
                ))
            for url in self.urls():
                with self.subTest(url=url), CaptureQueriesContext(connection) as queries:
                    self.assertEqual(self.client.get(url).status_code, 200)
                for query in queries:
                    self.assertTrue(query["sql"].lstrip().upper().startswith("SELECT"), query["sql"])
        self.assertFalse(MaintenanceSetting.objects.exists())

    def test_detail_fields(self):
        self.login()
        job = self.records["maintenance-interventions"]
        tire = self.records["tires"]
        installation = self.records["tire-installations"]
        inspection = self.records["tire-inspections"]
        oil = self.records["oil-changes"]
        part, service = job.cost_lines.all()
        vehicle = {"vehicle": job.vehicle_id, "vehicle_registration": job.vehicle.registration_number}
        position = {
            **vehicle, "tire": tire.pk, "tire_inventory_code": tire.inventory_code,
            "position": "AV_GAUCHE", "position_label": "ESSIEU 1 - Avant gauche",
        }
        reading = {
            "odometer_reading": oil.odometer_reading_id, "odometer_km": 1000,
            "reading_datetime": timestamp(oil.odometer_reading.reading_datetime),
        }
        expected = {
            "maintenance-interventions": {
                **vehicle, "id": job.pk, "reference": job.reference, "trailer": None,
                "trailer_registration": None, "category": self.category.pk,
                "category_name": self.category.name, "intervention_date": job.intervention_date.isoformat(),
                "odometer_km": 1000, "description": job.description, "diagnosis": "",
                "supplier": "", "invoice_number": "", "next_maintenance_date": None,
                "next_maintenance_km": None, "status": "OPEN", "status_label": "Ouverte",
                "notes": "", "created_at": timestamp(job.created_at), "updated_at": timestamp(job.updated_at),
                "cost_lines": [
                    {
                        "id": part.pk, "cost_type": "PART", "cost_type_label": "Piece de rechange",
                        "description": part.description, "quantity": "2.000", "unit_price": "25.500",
                        "amount": "51.000", "notes": "", "created_at": timestamp(part.created_at),
                    },
                    {
                        "id": service.pk, "cost_type": "SERVICE", "cost_type_label": "Service",
                        "description": service.description, "quantity": None, "unit_price": None,
                        "amount": "15.125", "notes": "", "created_at": timestamp(service.created_at),
                    },
                ],
            },
            "tires": {
                "id": tire.pk, "inventory_code": tire.inventory_code, "tire_type": self.kind.pk,
                "tire_type_name": self.kind.name, "max_km": None, "brand": "", "model": "",
                "serial_number": "", "manufacture_date": None, "created_at": timestamp(tire.created_at),
            },
            "tire-installations": {
                **position, "id": installation.pk, "installed_reading": installation.installed_reading_id,
                "installed_at": reading["reading_datetime"], "installed_odometer_km": 1000,
                "removed_reading": None, "removed_at": None, "removed_odometer_km": None,
                "removal_reason": "", "notes": "", "created_at": timestamp(installation.created_at),
            },
            "tire-inspections": {
                **position, **reading, "id": inspection.pk, "installation": installation.pk,
                "inspected_by": self.inspector.pk, "inspected_by_username": self.inspector.username,
                "result": "BON_ETAT", "result_label": "Bon état", "notes": "",
                "created_at": timestamp(inspection.created_at),
            },
            "oil-changes": {
                **vehicle, **reading, "id": oil.pk, "intervention": job.pk,
                "intervention_reference": job.reference, "intervention_date": job.intervention_date.isoformat(),
                "oil_type": "", "quantity_liters": None, "created_at": timestamp(oil.created_at),
            },
        }
        for name, body in expected.items():
            with self.subTest(resource=name):
                response = self.client.get(f"/api/v1/{name}/{body['id']}/")
                self.assertEqual(response.json(), body)

    def test_trailer_without_category_or_costs(self):
        self.login()
        trailer = Trailer.objects.create(registration_number="DEMO-AZIZ-Trailer")
        job = MaintenanceIntervention.objects.create(
            reference="DEMO-AZIZ-Repair", trailer=trailer, intervention_date=timezone.localdate(),
            description="DEMO-AZIZ-Entretien",
        )
        data = self.client.get(f"/api/v1/maintenance-interventions/{job.pk}/").json()
        self.assertEqual(data["trailer"], trailer.pk)
        self.assertEqual(data["trailer_registration"], trailer.registration_number)
        for field in ("vehicle", "vehicle_registration", "category", "category_name"):
            self.assertIsNone(data[field])
        self.assertEqual(data["cost_lines"], [])

    def test_removed_installation(self):
        self.login()
        installation = self.records["tire-installations"]
        reading = VehicleOdometerReading.objects.create(
            vehicle=installation.vehicle, reading_datetime=timezone.now() + timedelta(days=1),
            odometer_km=1500, source=VehicleOdometerReading.Source.MAINTENANCE,
        )
        remove_tire(installation, reading, removal_reason="DEMO-AZIZ-Usure")
        data = self.client.get(f"/api/v1/tire-installations/{installation.pk}/").json()
        self.assertEqual(data["removed_reading"], reading.pk)
        self.assertEqual(data["removed_at"], timestamp(reading.reading_datetime))
        self.assertEqual(data["removed_odometer_km"], 1500)
        self.assertEqual(data["removal_reason"], "DEMO-AZIZ-Usure")

    def test_list_query_counts(self):
        self.login()
        for size in (1, 10):
            if size == 10:
                for number in range(2, 11):
                    self.create_records(number)
            for name in self.records:
                with self.subTest(resource=name, rows=size):
                    count = 6 if name == "maintenance-interventions" else 5
                    with self.assertNumQueries(count + 1):  # One session authority lookup.
                        response = self.client.get(f"/api/v1/{name}/")
                    rows = response.json()["results"]
                    self.assertEqual(len(rows), size)
                    if name == "maintenance-interventions":
                        for row in rows:
                            self.assertEqual(len(row["cost_lines"]), 2)
