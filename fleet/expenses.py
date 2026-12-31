"""Monthly operating costs and current workshop indicators."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q, Sum
from django.utils import timezone

from inventory.models import InventoryArticle, PurchaseLine
from maintenance.models import MaintenanceIntervention, MaintenanceSetting, OilChange, TireInstallation
from maintenance.services import oil_schedule
from .models import FuelRefill, RoadTollPayment, Vehicle, VehicleOdometerReading
from .services import get_road_toll_overview


def money(value):
    return Decimal(value).quantize(Decimal(".001"), rounding=ROUND_HALF_UP)


def balance(article):
    return article.incoming - article.outgoing


def balances():
    return InventoryArticle.objects.annotate(
        incoming=Sum("stock_movements__quantity", filter=Q(stock_movements__movement_type="IN"), default=0),
        outgoing=Sum("stock_movements__quantity", filter=Q(stock_movements__movement_type="OUT"), default=0),
    )


def monthly_costs(start):
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    categories = ("fuel", "road", "maintenance", "direct")
    rows, ledger = {}, []
    totals = dict.fromkeys(categories + ("total", "stock"), money(0))

    def register(key, label):
        if key not in rows:
            rows[key] = dict(key=key, label=label, **dict.fromkeys(categories + ("total",), money(0)))
        return rows[key]

    for truck in Vehicle.objects.all():
        register(f"v{truck.pk}", truck.registration_number)

    def add(day, kind, value, label, vehicle=None, trailer=None):
        amount = money(value)
        totals[kind] += amount
        key = "stock"
        if kind != "stock":
            if vehicle:
                key, name = f"v{vehicle.pk}", vehicle.registration_number
            elif trailer:
                key, name = f"t{trailer.pk}", f"Remorque · {trailer.registration_number}"
            else:
                key, name = "other", "Sans affectation"
            row = register(key, name)
            row[kind] += amount
            row["total"] += amount
            totals["total"] += amount
        ledger.append(dict(day=day, kind=kind, amount=str(amount), label=label, key=key))

    for fill in FuelRefill.objects.filter(
        odometer_reading__reading_datetime__date__gte=start,
        odometer_reading__reading_datetime__date__lt=end,
    ).select_related("odometer_reading__vehicle", "driver"):
        reading = fill.odometer_reading
        label = f"{fill.liters} L × {fill.unit_price} TND · {reading.odometer_km} km"
        add(timezone.localdate(reading.reading_datetime), "fuel", fill.total_cost,
            " · ".join(filter(None, [label, fill.invoice_number, fill.supplier, str(fill.driver or "")])), reading.vehicle)
    for fee in RoadTollPayment.objects.filter(payment_date__gte=start, payment_date__lt=end).select_related("vehicle"):
        add(fee.payment_date, "road", fee.amount, f"{fee.reference} · {fee.duration_months} mois", fee.vehicle)
    jobs = MaintenanceIntervention.objects.filter(
        intervention_date__gte=start, intervention_date__lt=end, status="COMPLETED"
    ).select_related("vehicle", "trailer", "oil_change").annotate(expense=Sum("cost_lines__amount", default=0))
    for job in jobs:
        oil = getattr(job, "oil_change", None)
        label = f"{job.reference} · {job.description}"
        if oil:
            label += f" · {oil.oil_type} · {job.odometer_km} km"
        add(job.intervention_date, "maintenance", job.expense, label, job.vehicle, job.trailer)
    for line in PurchaseLine.objects.filter(
        purchase__status="VALIDATED", purchase__invoice_date__gte=start, purchase__invoice_date__lt=end,
        intervention__isnull=True,
    ).select_related("purchase__supplier", "vehicle", "trailer"):
        add(line.purchase.invoice_date, line.line_type.lower(), line.amount,
            f"{line.purchase} · {line.description} × {line.quantity}", line.vehicle, line.trailer)

    def formatted(row):
        return {k: str(v) for k, v in row.items()}

    tire_events = []
    fits = TireInstallation.objects.filter(
        Q(installed_reading__reading_datetime__date__gte=start, installed_reading__reading_datetime__date__lt=end)
        | Q(removed_reading__reading_datetime__date__gte=start, removed_reading__reading_datetime__date__lt=end)
    ).select_related("installed_reading", "removed_reading", "vehicle", "tire")
    for fit in fits:
        for action, reading in (("Montage", fit.installed_reading), ("Démontage", fit.removed_reading)):
            if reading and start <= timezone.localdate(reading.reading_datetime) < end:
                tire_events.append(dict(day=timezone.localdate(reading.reading_datetime), action=action,
                                        km=reading.odometer_km, vehicle=str(fit.vehicle), code=fit.tire.inventory_code,
                                        position=fit.get_position_display(),
                                        reason=fit.removal_reason if action == "Démontage" else ""))
    return dict(totals=formatted(totals), vehicles=[formatted(r) for r in rows.values()],
                tire_events=sorted(tire_events, key=lambda r: r["day"], reverse=True),
                ledger=sorted(ledger, key=lambda r: r["day"], reverse=True))


def current_status():
    settings = MaintenanceSetting.objects.filter(pk=1).first() or MaintenanceSetting()
    latest = dict(VehicleOdometerReading.objects.order_by("vehicle_id", "-reading_datetime", "-id")
                  .distinct("vehicle_id").values_list("vehicle_id", "odometer_km"))
    oils = dict(OilChange.objects.filter(intervention__status="COMPLETED")
                .order_by("vehicle_id", "-odometer_reading__reading_datetime", "-id")
                .distinct("vehicle_id").values_list("vehicle_id", "odometer_reading__odometer_km"))
    alerts = []
    for toll in get_road_toll_overview():
        pk = toll["vehicle_id"]
        schedule = oil_schedule(oils[pk], latest[pk], settings) if pk in oils and pk in latest else {}
        alerts.append(dict(vehicle=toll["registration_number"], km=latest.get(pk), road=toll["status_label"],
                           until=toll["valid_until"], last=oils.get(pk), due=schedule.get("next_due_km"),
                           remaining=schedule.get("remaining_km"), status=schedule.get("status", "NO_HISTORY")))
    tires = []
    for fit in TireInstallation.objects.filter(removed_reading=None).select_related(
        "vehicle", "installed_reading", "tire__tire_type"
    ):
        used = max(0, latest.get(fit.vehicle_id, 0) - fit.installed_reading.odometer_km)
        tires.append(dict(id=fit.pk, vehicle=str(fit.vehicle), code=fit.tire.inventory_code,
                          position=fit.get_position_display(), used=used, limit=fit.tire.tire_type.max_km))
    stock = [dict(id=a.pk, name=str(a), unit=a.unit.code, quantity=f"{balance(a):.3f}", category=a.category.name)
             for a in balances().select_related("unit", "category")]
    pending = PurchaseLine.objects.filter(purchase__status="VALIDATED", line_type="STOCK").select_related(
        "article__unit", "purchase__supplier"
    ).annotate(received=Sum("receipt_lines__quantity_received",
                            filter=Q(receipt_lines__receipt__status="CONFIRMED"), default=0))
    deliveries = [dict(id=p.pk, label=f"{p.purchase} · {p.article}", remaining=f"{p.quantity - p.received:.3f}",
                       unit=p.article.unit.code) for p in pending if p.quantity > p.received]
    return dict(alerts=alerts, tires=tires, stock=stock, deliveries=deliveries)
