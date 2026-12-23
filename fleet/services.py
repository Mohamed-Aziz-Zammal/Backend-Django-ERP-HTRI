
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone


from fleet.models import Vehicle, VehicleOdometerReading, FuelRefill, RoadTollPayment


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


def get_full_tank_consumption_report(
    date_from=None,
    date_to=None,
    vehicle_id=None,
):
    """
    Calcule la consommation réelle entre deux pleins successifs.

    Le premier plein définit le point de départ.
    Les ravitaillements suivants, partiels ou complets,
    sont additionnés jusqu'au plein complet suivant.
    """

    if date_from and date_to and date_from > date_to:
        raise ValueError(
            "La date de début doit être antérieure ou égale à la date de fin."
        )

    refills = FuelRefill.objects.select_related(
        "odometer_reading",
        "odometer_reading__vehicle",
    )

    if vehicle_id:
        refills = refills.filter(
            odometer_reading__vehicle_id=vehicle_id
        )

    refills = refills.order_by(
        "odometer_reading__vehicle_id",
        "odometer_reading__reading_datetime",
        "id",
    )

    refills_by_vehicle = {}

    for refill in refills:
        vehicle = refill.odometer_reading.vehicle
        refills_by_vehicle.setdefault(vehicle.id, {
            "vehicle": vehicle,
            "refills": [],
        })
        refills_by_vehicle[vehicle.id]["refills"].append(refill)

    vehicles_report = []
    total_liters = Decimal("0.00")
    total_km = 0
    total_cycles = 0

    for data in refills_by_vehicle.values():
        vehicle = data["vehicle"]
        vehicle_refills = data["refills"]

        full_tank_indexes = [
            index
            for index, refill in enumerate(vehicle_refills)
            if refill.is_full_tank
        ]

        cycles = []

        for position in range(1, len(full_tank_indexes)):
            start_index = full_tank_indexes[position - 1]
            end_index = full_tank_indexes[position]

            start_refill = vehicle_refills[start_index]
            end_refill = vehicle_refills[end_index]

            start_reading = start_refill.odometer_reading
            end_reading = end_refill.odometer_reading

            cycle_refills = vehicle_refills[
                start_index + 1:end_index + 1
            ]

            cycle_liters = sum(
                (refill.liters for refill in cycle_refills),
                Decimal("0.00"),
            )

            kilometers = (
                end_reading.odometer_km - start_reading.odometer_km
            )

            consumption = None
            status = "COMPLETED"

            if kilometers <= 0:
                status = "INVALID_DISTANCE"
            else:
                consumption = (
                    cycle_liters * Decimal("100")
                    / Decimal(kilometers)
                ).quantize(Decimal("0.01"))

            closing_date = timezone.localdate(
                end_reading.reading_datetime
            )

            if date_from and closing_date < date_from:
                continue

            if date_to and closing_date > date_to:
                continue

            cycles.append({
                "start_date": start_reading.reading_datetime,
                "end_date": end_reading.reading_datetime,
                "odometer_start": start_reading.odometer_km,
                "odometer_end": end_reading.odometer_km,
                "kilometers": kilometers,
                "refill_count": len(cycle_refills),
                "total_liters": cycle_liters,
                "consumption_l_per_100km": consumption,
                "status": status,
            })

            if status == "COMPLETED":
                total_liters += cycle_liters
                total_km += kilometers
                total_cycles += 1

        if cycles:
            vehicles_report.append({
                "vehicle_id": vehicle.id,
                "registration_number": vehicle.registration_number,
                "cycles": cycles,
            })

    average_consumption = None

    if total_km > 0:
        average_consumption = (
            total_liters * Decimal("100") / Decimal(total_km)
        ).quantize(Decimal("0.01"))

    return {
        "date_from": date_from,
        "date_to": date_to,
        "vehicles": vehicles_report,
        "totals": {
            "completed_cycles": total_cycles,
            "total_liters": total_liters,
            "total_km": total_km,
            "average_consumption_l_per_100km": average_consumption,
        },
    }


def _build_road_toll_row(vehicle, payment, today):
    if payment is None:
        status = RoadTollPayment.Status.NO_PAYMENT
        return {
            "vehicle_id": vehicle.id,
            "registration_number": vehicle.registration_number,
            "status": status,
            "status_label": status.label,
            "last_payment": None,
            "valid_until": None,
            "alert_start_date": None,
            "days_remaining": None,
        }

    status = payment.get_status(today)

    return {
        "vehicle_id": vehicle.id,
        "registration_number": vehicle.registration_number,
        "status": status,
        "status_label": status.label,
        "last_payment": payment,
        "valid_until": payment.valid_until,
        "alert_start_date": payment.alert_start_date,
        "days_remaining": (payment.valid_until - today).days,
    }


def get_road_toll_status(vehicle, today=None):
    today = today or timezone.localdate()

    payment = (
        RoadTollPayment.objects
        .filter(vehicle=vehicle, valid_from__lte=today)
        .order_by("-valid_until", "-id")
        .first()
    )

    return _build_road_toll_row(vehicle, payment, today)


def get_road_toll_overview(today=None):
    today = today or timezone.localdate()

    latest_by_vehicle = {}

    payments = (
        RoadTollPayment.objects
        .filter(valid_from__lte=today)
        .order_by("vehicle_id", "-valid_until", "-id")
    )

    for payment in payments:
        latest_by_vehicle.setdefault(payment.vehicle_id, payment)

    return [
        _build_road_toll_row(vehicle, latest_by_vehicle.get(vehicle.id), today)
        for vehicle in Vehicle.objects.order_by("registration_number")
    ]


def get_road_toll_attention_list(today=None, include_no_payment=True):
    Status = RoadTollPayment.Status

    priority = {
        Status.EXPIRED: 0,
        Status.EXPIRING_SOON: 1,
        Status.NO_PAYMENT: 2,
    }

    rows = [
        row
        for row in get_road_toll_overview(today)
        if row["status"] in priority
        and (include_no_payment or row["status"] != Status.NO_PAYMENT)
    ]

    rows.sort(
        key=lambda row: (
            priority[row["status"]],
            row["days_remaining"] if row["days_remaining"] is not None else 0,
            row["registration_number"],
        )
    )

    return rows