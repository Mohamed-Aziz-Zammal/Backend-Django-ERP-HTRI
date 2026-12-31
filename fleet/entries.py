"""Validated, atomic workshop entries. No client-supplied status or calculated totals."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers as s

from inventory.models import (
    InventoryArticle, InventoryCategory, Purchase, PurchaseLine, PurchaseReceipt,
    PurchaseReceiptLine, StockMovement, Supplier, UnitOfMeasure,
)
from inventory.services import confirm_purchase_receipt, validate_purchase
from maintenance.models import (
    MaintenanceCostLine, MaintenanceIntervention, OilChange, Tire, TireInstallation, TireType,
)
from maintenance.services import install_tire, remove_tire
from .expenses import balance, balances
from .models import Driver, FuelRefill, RoadTollPayment, Vehicle, VehicleOdometerReading


def create(model, **fields):
    instance = model(**fields)
    instance.full_clean()
    instance.save()
    return instance


def reference(model, **filters):
    return s.PrimaryKeyRelatedField(queryset=model.objects.filter(**filters))


class Reading(s.Serializer):
    vehicle = reference(Vehicle)
    at = s.DateTimeField()
    km = s.IntegerField(min_value=0, max_value=999999999)

    def reading(self, data, source="MAINTENANCE"):
        vehicle = Vehicle.objects.select_for_update().get(pk=data.pop("vehicle").pk)
        return VehicleOdometerReading.objects.create(
            vehicle=vehicle, reading_datetime=data.pop("at"), odometer_km=data.pop("km"), source=source,
        )

    def create(self, data):
        return self.reading(data, "MANUAL")


class Fuel(Reading):
    liters = s.DecimalField(10, 2, min_value=Decimal(".01"))
    unit_price = s.DecimalField(10, 3, min_value=Decimal(".001"))
    is_full_tank = s.BooleanField(default=False)
    driver = s.PrimaryKeyRelatedField(queryset=Driver.objects.all(), required=False)
    invoice_number = s.CharField(max_length=100, required=False)
    supplier = s.CharField(max_length=200, required=False)

    def create(self, data):
        return create(FuelRefill, odometer_reading=self.reading(data, "FUEL"), **data)


class Road(s.ModelSerializer):
    duration_months = s.IntegerField(min_value=1, max_value=32767)

    class Meta:
        model = RoadTollPayment
        fields = ("vehicle", "payment_date", "amount", "duration_months", "reference")

    def validate(self, data):
        if data["payment_date"].year * 12 + data["payment_date"].month - 1 + data["duration_months"] >= 120000:
            raise s.ValidationError("Fin de validité hors limites.")
        return data


class Repair(Reading):
    reference = s.CharField(max_length=50)
    description = s.CharField(max_length=255)
    amount = s.DecimalField(14, 3, min_value=Decimal(0))
    invoice_number = s.CharField(max_length=100, required=False)
    supplier = s.CharField(max_length=255, required=False)
    cost_type = s.ChoiceField(choices=MaintenanceCostLine.CostType.choices, default="SERVICE")

    def create(self, data):
        reading = self.reading(data)
        price, kind = data.pop("amount"), data.pop("cost_type")
        oil = {k: data.pop(k) for k in ("oil_type", "quantity_liters") if k in data}
        job = create(MaintenanceIntervention, vehicle=reading.vehicle, odometer_km=reading.odometer_km,
                     intervention_date=timezone.localdate(reading.reading_datetime), status="COMPLETED", **data)
        create(MaintenanceCostLine, intervention=job, description=job.description, amount=price, cost_type=kind)
        if oil:
            create(OilChange, intervention=job, vehicle=reading.vehicle, odometer_reading=reading, **oil)
        return job


class Oil(Repair):
    oil_type = s.CharField(max_length=100)
    quantity_liters = s.DecimalField(8, 2, min_value=Decimal(".01"))


class Install(Reading):
    tire = reference(Tire)
    position = s.ChoiceField(choices=TireInstallation.Position.choices)

    def create(self, data):
        reading = self.reading(data)
        return install_tire(vehicle=reading.vehicle, installed_reading=reading, **data)


class Remove(Reading):
    installation = reference(TireInstallation, removed_reading=None)
    removal_reason = s.CharField(max_length=100)

    def create(self, data):
        return remove_tire(removed_reading=self.reading(data), **data)


class Line(s.Serializer):
    article = s.PrimaryKeyRelatedField(queryset=InventoryArticle.objects.filter(is_active=True), required=False)
    vehicle = s.PrimaryKeyRelatedField(queryset=Vehicle.objects.all(), required=False)
    description = s.CharField(max_length=200, required=False)
    quantity = s.DecimalField(12, 3, min_value=Decimal(".001"))
    unit_price = s.DecimalField(12, 3, min_value=Decimal(0))

    def validate(self, data):
        if ("article" in data) == ("vehicle" in data):
            raise s.ValidationError("Choisissez un article de stock ou un camion pour un achat direct.")
        if "vehicle" in data and not data.get("description"):
            raise s.ValidationError("Indiquez la désignation de l’achat direct.")
        data.setdefault("description", getattr(data.get("article"), "name", ""))
        data["line_type"] = "STOCK" if "article" in data else "DIRECT"
        return data


class Invoice(s.Serializer):
    supplier = reference(Supplier, is_active=True)
    invoice_date = s.DateField()
    invoice_number = s.CharField(max_length=100)
    lines = Line(many=True, allow_empty=False, max_length=200)

    def create(self, data):
        lines = data.pop("lines")
        purchase = create(Purchase, **data)
        for row in lines:
            PurchaseLine.objects.create(purchase=purchase, **row)
        return validate_purchase(purchase.pk)


class Receipt(s.Serializer):
    line = reference(PurchaseLine, purchase__status="VALIDATED", line_type="STOCK")
    receipt_number = s.CharField(max_length=50)
    receipt_date = s.DateField()
    quantity = s.DecimalField(12, 3, min_value=Decimal(".001"))

    def create(self, data):
        line, quantity = data.pop("line"), data.pop("quantity")
        receipt = create(PurchaseReceipt, purchase=line.purchase, **data)
        create(PurchaseReceiptLine, receipt=receipt, purchase_line=line, quantity_received=quantity)
        return confirm_purchase_receipt(receipt.pk)


class Withdrawal(s.Serializer):
    article = reference(InventoryArticle, is_active=True)
    quantity = s.DecimalField(12, 3, min_value=Decimal(".001"))
    notes = s.CharField(max_length=500)

    def create(self, data):
        pk = data["article"].pk
        InventoryArticle.objects.select_for_update().get(pk=pk)
        if data["quantity"] > balance(balances().get(pk=pk)):
            raise ValidationError({"quantity": "Stock disponible insuffisant."})
        return create(StockMovement, movement_type="OUT", **data)


class Article(s.ModelSerializer):
    category = reference(InventoryCategory, is_active=True)
    unit = reference(UnitOfMeasure, is_active=True)

    class Meta:
        model = InventoryArticle
        fields = ("reference", "name", "category", "unit")


class Vendor(s.ModelSerializer):
    class Meta:
        model = Supplier
        fields = ("code", "name", "phone")


class Unit(s.ModelSerializer):
    class Meta:
        model = UnitOfMeasure
        fields = ("code", "name")


class Category(s.ModelSerializer):
    class Meta:
        model = InventoryCategory
        fields = ("name",)


class TireSize(s.ModelSerializer):
    max_km = s.IntegerField(min_value=1, max_value=2147483647, required=False)

    class Meta:
        model = TireType
        fields = ("name", "max_km")


class NewTire(s.ModelSerializer):
    class Meta:
        model = Tire
        fields = ("inventory_code", "tire_type", "brand", "serial_number")


ENTRIES = {
    "fuel": Fuel, "road": Road, "reading": Reading, "repair": Repair, "oil": Oil,
    "install": Install, "remove": Remove, "tire": NewTire, "size": TireSize,
    "invoice": Invoice, "receipt": Receipt, "withdrawal": Withdrawal,
    "article": Article, "supplier": Vendor, "unit": Unit, "category": Category,
}


@transaction.atomic
def record(serializer, payload):
    entry = serializer(data=payload)
    entry.is_valid(raise_exception=True)
    return entry.save()
