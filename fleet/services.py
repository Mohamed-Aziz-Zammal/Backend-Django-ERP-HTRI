
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from fleet.models import Vehicle, VehicleOdometerReading, FuelRefill


def get_fuel_report(date_from=None, date_to=None, vehicle_id=None):
    """
    Rapport carburant par camion.

    Les coûts et litres sont calculés sur les ravitaillements
    de la période choisie.

    Les kilomètres sont calculés entre chaque ravitaillement
    et le relevé kilométrique précédent du même véhicule.
    """

    if date_from and date_to and date_from > date_to:
        raise ValueError(
            "La date de début doit être antérieure ou égale à la date de fin."
        )

    refills = FuelRefill.objects.select_related(
        "odometer_reading",
        "odometer_reading__vehicle",
        "driver",
    )

    if date_from:
        start_datetime = timezone.make_aware(
            datetime.combine(date_from, time.min)
        )
        refills = refills.filter(
            odometer_reading__reading_datetime__gte=start_datetime
        )

    if date_to:
        end_datetime = timezone.make_aware(
            datetime.combine(date_to + timedelta(days=1), time.min)
        )
        refills = refills.filter(
            odometer_reading__reading_datetime__lt=end_datetime
        )

    if vehicle_id:
        refills = refills.filter(
            odometer_reading__vehicle_id=vehicle_id
        )

    report = {}

    for refill in refills.order_by(
        "odometer_reading__vehicle_id",
        "odometer_reading__reading_datetime",
    ):
        reading = refill.odometer_reading
        vehicle = reading.vehicle

        if vehicle.id not in report:
            report[vehicle.id] = {
                "vehicle_id": vehicle.id,
                "registration_number": vehicle.registration_number,
                "vehicle_type": vehicle.vehicle_type,
                "refill_count": 0,
                "total_liters": Decimal("0.00"),
                "total_cost": Decimal("0.00"),
                "total_km": 0,
                "details": [],
            }

        previous_reading = (
            VehicleOdometerReading.objects.filter(
                vehicle=vehicle,
                reading_datetime__lt=reading.reading_datetime,
            )
            .order_by("-reading_datetime")
            .first()
        )

        kilometers = None

        if previous_reading:
            kilometers = reading.odometer_km - previous_reading.odometer_km

        report_row = report[vehicle.id]

        report_row["refill_count"] += 1
        report_row["total_liters"] += refill.liters
        report_row["total_cost"] += refill.total_cost

        if kilometers is not None:
            report_row["total_km"] += kilometers

        report_row["details"].append({
            "date": reading.reading_datetime,
            "driver": refill.driver.full_name if refill.driver else None,
            "odometer_start": (
                previous_reading.odometer_km
                if previous_reading else None
            ),
            "odometer_end": reading.odometer_km,
            "kilometers": kilometers,
            "liters": refill.liters,
            "unit_price": refill.unit_price,
            "total_cost": refill.total_cost,
        })

    rows = list(report.values())

    total_liters = sum(
        (row["total_liters"] for row in rows),
        Decimal("0.00"),
    )

    total_cost = sum(
        (row["total_cost"] for row in rows),
        Decimal("0.00"),
    )

    total_km = sum(
        row["total_km"] for row in rows
    )

    return {
        "date_from": date_from,
        "date_to": date_to,
        "vehicles": rows,
        "totals": {
            "refill_count": sum(row["refill_count"] for row in rows),
            "total_liters": total_liters,
            "total_cost": total_cost,
            "total_km": total_km,
        },
    }
