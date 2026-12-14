
from datetime import date

from django.core.exceptions import ValidationError
from django.test import TestCase

from inventory.models import (
    InventoryArticle,
    InventoryCategory,
    Purchase,
    PurchaseLine,
    Supplier,
    UnitOfMeasure,
)


class PurchaseLineProtectionTests(TestCase):

    def setUp(self):
        self.unit = UnitOfMeasure.objects.create(
            code="PCE",
            name="Pièce",
        )

        self.category = InventoryCategory.objects.create(
            name="Test Category",
        )

        self.article = InventoryArticle.objects.create(
            reference="TEST-ART-001",
            name="Test Article",
            category=self.category,
            unit=self.unit,
        )

        self.supplier = Supplier.objects.create(
            code="TEST-SUP-001",
            name="Test Supplier",
        )

        self.purchase = Purchase.objects.create(
            supplier=self.supplier,
            invoice_number="TEST-INV-001",
            invoice_date=date.today(),
        )

    def create_line(self, description="Test line"):
        return PurchaseLine.objects.create(
            purchase=self.purchase,
            line_type=PurchaseLine.LineType.STOCK,
            article=self.article,
            description=description,
            quantity=2,
            unit_price=5,
        )

    def validate_purchase(self):
        self.purchase.status = Purchase.Status.VALIDATED
        self.purchase.save(
            update_fields=["status", "updated_at"]
        )

    def test_draft_purchase_allows_line_creation(self):
        line = self.create_line()

        self.assertTrue(
            PurchaseLine.objects.filter(pk=line.pk).exists()
        )

    def test_draft_purchase_allows_line_update(self):
        line = self.create_line()
        line.description = "Updated description"
        line.save()

        line.refresh_from_db()
        self.assertEqual(line.description, "Updated description")

    def test_draft_purchase_allows_line_deletion(self):
        line = self.create_line()
        line_id = line.pk
        line.delete()

        self.assertFalse(
            PurchaseLine.objects.filter(pk=line_id).exists()
        )

    def test_validated_purchase_rejects_new_line(self):
        self.validate_purchase()

        with self.assertRaises(ValidationError):
            self.create_line()

    def test_validated_purchase_rejects_line_update(self):
        line = self.create_line()
        self.validate_purchase()

        line.description = "Forbidden update"

        with self.assertRaises(ValidationError):
            line.save()

    def test_validated_purchase_rejects_line_deletion(self):
        line = self.create_line()
        self.validate_purchase()

        with self.assertRaises(ValidationError):
            line.delete()

# Create your tests here.
