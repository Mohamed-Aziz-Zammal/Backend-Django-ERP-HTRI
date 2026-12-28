from datetime import date
from decimal import Decimal
from unittest.mock import patch

from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER
from fleet.models import Trailer, Vehicle
from maintenance.models import MaintenanceIntervention

from .models import (
    InventoryArticle, InventoryCategory, Purchase, PurchaseLine, PurchaseReceipt,
    StockMovement, Supplier, UnitOfMeasure,
)
from .services import confirm_purchase_receipt, validate_purchase


def timestamp(value):
    return timezone.localtime(value).isoformat()


class InventoryReadApiTests(TestCase):
    @staticmethod
    def create_records(number):
        prefix = f"DEMO-AZIZ-{number:02d}"
        day = date(2026, 1, number)
        unit = UnitOfMeasure.objects.create(code=f"U{number}", name=f"{prefix}-Unité")
        category = InventoryCategory.objects.create(name=f"{prefix}-Catégorie")
        article = InventoryArticle.objects.create(
            reference=prefix, name=f"{prefix}-Article", category=category, unit=unit,
        )
        supplier = Supplier.objects.create(code=prefix, name=f"{prefix}-Fournisseur")
        purchase = Purchase.objects.create(supplier=supplier, invoice_number=prefix, invoice_date=day)
        stock = [
            purchase.lines.create(
                line_type="STOCK", article=article, description=f"{prefix}-Stock-{i}",
                quantity=Decimal("2.000"), unit_price=Decimal("25.500"),
            )
            for i in (1, 2)
        ]
        vehicle = Vehicle.objects.create(registration_number=prefix, vehicle_type="Tracteur")
        job = MaintenanceIntervention.objects.create(
            reference=prefix, vehicle=vehicle, intervention_date=day, description=prefix,
        )
        purchase.lines.create(
            line_type="DIRECT", vehicle=vehicle, intervention=job,
            description=f"{prefix}-Direct", amount=Decimal("150.125"),
        )
        purchase = validate_purchase(purchase.pk)
        receipt = PurchaseReceipt.objects.create(purchase=purchase, receipt_number=prefix, receipt_date=day)
        for line in stock:
            receipt.lines.create(purchase_line=line, quantity_received=Decimal("1.250"))
        receipt = confirm_purchase_receipt(receipt.pk)
        movement = StockMovement.objects.get(receipt_line__purchase_line=stock[0])
        return {
            "articles": article, "inventory-categories": category, "units": unit,
            "suppliers": supplier, "purchases": purchase, "receipts": receipt,
            "stock-movements": movement,
        }

    @classmethod
    def setUpTestData(cls):
        cls.records = cls.create_records(1)

    def login(self, role=FLEET_MANAGER, superuser=False):
        name = "admin" if superuser else (role or "user")
        user = get_user_model().objects.create_user(
            username=f"DEMO-AZIZ-{name}",
            email=f"DEMO-AZIZ-stock-{name}@example.test",
            is_superuser=superuser,
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def urls(self):
        for name, obj in self.records.items():
            yield f"/api/v1/{name}/"
            yield f"/api/v1/{name}/{obj.pk}/"

    def detail(self, name, obj):
        response = self.client.get(f"/api/v1/{name}/{obj.pk}/")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_category_routes(self):
        pk = self.records["inventory-categories"].pk
        self.assertEqual(reverse("inventory-category-list"), "/api/v1/inventory-categories/")
        self.assertEqual(reverse("inventory-category-detail", args=[pk]), f"/api/v1/inventory-categories/{pk}/")

    def test_access_and_post(self):
        for role in ("anonymous", None, DATA_ENTRY, PLANNER, DISPATCHER, FLEET_MANAGER, "admin"):
            if role == "admin":
                self.login(None, superuser=True)
            elif role != "anonymous":
                self.login(role)
            status = 200 if role in (FLEET_MANAGER, "admin") else 403
            for url in self.urls():
                with self.subTest(role=role, url=url):
                    self.assertEqual(self.client.get(url).status_code, status)
                    if status == 200:
                        self.assertEqual(self.client.post(url, {}).status_code, 405)
        for name, obj in self.records.items():
            self.assertEqual(type(obj).objects.count(), 2 if name == "stock-movements" else 1)

    def test_get_is_select_only(self):
        self.login()
        with patch("inventory.services.validate_purchase", side_effect=AssertionError), \
             patch("inventory.services.confirm_purchase_receipt", side_effect=AssertionError):
            for url in self.urls():
                with self.subTest(url=url):
                    with CaptureQueriesContext(connection) as queries:
                        self.assertEqual(self.client.get(url).status_code, 200)
                    for query in queries:
                        self.assertTrue(query["sql"].lstrip().upper().startswith("SELECT"), query["sql"])

    def test_catalog_details(self):
        self.login()
        unit = self.records["units"]
        category = self.records["inventory-categories"]
        article = self.records["articles"]
        supplier = self.records["suppliers"]
        self.assertEqual(self.detail("units", unit), {
            "id": unit.pk, "code": unit.code, "name": unit.name, "is_active": True,
            "created_at": timestamp(unit.created_at),
        })
        self.assertEqual(self.detail("inventory-categories", category), {
            "id": category.pk, "name": category.name, "description": "", "is_active": True,
            "created_at": timestamp(category.created_at),
        })
        self.assertEqual(self.detail("articles", article), {
            "id": article.pk, "reference": article.reference, "name": article.name,
            "category": category.pk, "category_name": category.name, "unit": unit.pk,
            "unit_name": unit.name, "unit_code": unit.code, "description": "",
            "is_active": True, "created_at": timestamp(article.created_at),
        })
        supplier.is_active = False
        supplier.save(update_fields=["is_active"])
        self.assertEqual(self.detail("suppliers", supplier), {
            "id": supplier.pk, "code": supplier.code, "name": supplier.name, "is_active": False,
            "phone": "", "email": "", "address": "", "tax_identifier": "",
            "created_at": timestamp(supplier.created_at),
        })

    def test_purchase_with_stock_and_direct_lines(self):
        self.login()
        purchase = self.records["purchases"]
        supplier = self.records["suppliers"]
        article = self.records["articles"]
        first, second, direct = purchase.lines.all()
        lines = [{
            "id": line.pk, "line_type": "STOCK", "line_type_label": "Achat pour stock",
            "article": article.pk, "article_reference": article.reference, "article_name": article.name,
            "description": line.description, "vehicle": None, "vehicle_registration": None,
            "trailer": None, "trailer_registration": None, "intervention": None,
            "intervention_reference": None, "quantity": "2.000", "unit_price": "25.500",
            "amount": "51.000", "notes": "", "created_at": timestamp(line.created_at),
        } for line in (first, second)]
        lines.append({
            "id": direct.pk, "line_type": "DIRECT", "line_type_label": "Achat direct",
            "article": None, "article_reference": None, "article_name": None,
            "description": direct.description, "vehicle": direct.vehicle_id,
            "vehicle_registration": direct.vehicle.registration_number,
            "trailer": None, "trailer_registration": None, "intervention": direct.intervention_id,
            "intervention_reference": direct.intervention.reference, "quantity": None,
            "unit_price": None, "amount": "150.125", "notes": "", "created_at": timestamp(direct.created_at),
        })
        self.assertEqual(self.detail("purchases", purchase), {
            "id": purchase.pk, "supplier": supplier.pk, "supplier_code": supplier.code,
            "supplier_name": supplier.name, "invoice_number": purchase.invoice_number,
            "invoice_date": purchase.invoice_date.isoformat(), "status": "VALIDATED",
            "status_label": "Validée", "notes": "", "created_at": timestamp(purchase.created_at),
            "updated_at": timestamp(purchase.updated_at), "lines": lines,
        })

    def test_draft_preserves_stored_and_null_amounts(self):
        self.login()
        purchase = Purchase.objects.create(
            supplier=self.records["suppliers"], invoice_number="DEMO-AZIZ-Draft", invoice_date=date.today()
        )
        self.assertEqual(self.detail("purchases", purchase)["lines"], [])
        trailer = Trailer.objects.create(registration_number="DEMO-AZIZ-Trailer")
        line = purchase.lines.create(
            line_type="STOCK", article=self.records["articles"], description="DEMO-AZIZ-Stock",
            quantity=Decimal("2"), unit_price=Decimal("3"),
        )
        # Deliberately bypass clean() to distinguish the stored amount from a recalculation.
        PurchaseLine.objects.filter(pk=line.pk).update(amount=Decimal("7.123"))
        purchase.lines.create(line_type="DIRECT", trailer=trailer, description="DEMO-AZIZ-Direct")
        stock, direct = self.detail("purchases", purchase)["lines"]
        self.assertEqual(stock["amount"], "7.123")
        self.assertIsNone(direct["amount"])
        self.assertEqual(direct["trailer"], trailer.pk)
        self.assertEqual(direct["trailer_registration"], trailer.registration_number)

    def test_receipt_details(self):
        self.login()
        receipt = self.records["receipts"]
        purchase = self.records["purchases"]
        article = self.records["articles"]
        self.assertEqual(self.detail("receipts", receipt), {
            "id": receipt.pk, "purchase": purchase.pk, "invoice_number": purchase.invoice_number,
            "supplier": purchase.supplier_id, "supplier_name": purchase.supplier.name,
            "receipt_number": receipt.receipt_number, "receipt_date": receipt.receipt_date.isoformat(),
            "status": "CONFIRMED", "status_label": "Confirmée", "notes": "",
            "created_at": timestamp(receipt.created_at), "updated_at": timestamp(receipt.updated_at),
            "lines": [{
                "id": line.pk, "purchase_line": line.purchase_line_id, "article": article.pk,
                "article_reference": article.reference, "article_name": article.name,
                "description": line.purchase_line.description, "quantity_received": "1.250",
                "notes": "", "created_at": timestamp(line.created_at),
            } for line in receipt.lines.all()],
        })
        draft = PurchaseReceipt.objects.create(
            purchase=purchase, receipt_number="DEMO-AZIZ-Draft", receipt_date=date.today()
        )
        data = self.detail("receipts", draft)
        self.assertEqual(data["status"], "DRAFT")
        self.assertEqual(data["lines"], [])

    def test_stock_movement_details(self):
        self.login()
        movement = self.records["stock-movements"]
        article = self.records["articles"]
        receipt = self.records["receipts"]
        self.assertEqual(self.detail("stock-movements", movement), {
            "id": movement.pk, "article": article.pk, "article_reference": article.reference,
            "article_name": article.name, "unit_code": article.unit.code, "movement_type": "IN",
            "movement_type_label": "Entrée", "quantity": "1.250", "receipt_line": movement.receipt_line_id,
            "receipt": receipt.pk, "receipt_number": receipt.receipt_number,
            "movement_date": timestamp(movement.movement_date), "notes": movement.notes,
        })
        StockMovement.objects.filter(pk=movement.pk).update(receipt_line=None)
        data = self.detail("stock-movements", movement)
        for field in ("receipt_line", "receipt", "receipt_number"):
            self.assertIsNone(data[field])

    def test_list_query_counts(self):
        self.login()
        nested = {"purchases": 3, "receipts": 2}
        for size in (1, 10):
            if size == 10:
                for number in range(2, 11):
                    self.create_records(number)
            for name in self.records:
                with self.subTest(resource=name, size=size):
                    with self.assertNumQueries(7 if name in nested else 6):  # Includes session authority.
                        response = self.client.get(f"/api/v1/{name}/")
                    rows = response.json()["results"]
                    self.assertEqual(len(rows), size * 2 if name == "stock-movements" else size)
                    if name in nested:
                        for row in rows:
                            self.assertEqual(len(row["lines"]), nested[name])
