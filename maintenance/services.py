
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import TireInstallation


@transaction.atomic
def install_tire(
    tire,
    vehicle,
    position,
    installed_reading,
    notes=""
):
    # Vérifier que le pneu n'est pas déjà monté
    if TireInstallation.objects.filter(
        tire=tire,
        removed_reading__isnull=True
    ).exists():
        raise ValidationError(
            "Ce pneu est déjà installé sur un camion."
        )

    # Vérifier que la position est disponible
    if TireInstallation.objects.filter(
        vehicle=vehicle,
        position=position,
        removed_reading__isnull=True
    ).exists():
        raise ValidationError(
            "Cette position possède déjà un pneu installé."
        )

    installation = TireInstallation(
        tire=tire,
        vehicle=vehicle,
        position=position,
        installed_reading=installed_reading,
        notes=notes
    )

    installation.full_clean()
    installation.save()

    return installation


@transaction.atomic
def remove_tire(
    installation,
    removed_reading,
    removal_reason="",
    notes=None
):
    # Vérifier que le montage est encore actif
    current_installation = (
        TireInstallation.objects
        .select_for_update()
        .get(pk=installation.pk)
    )

    if current_installation.removed_reading_id is not None:
        raise ValidationError(
            "Ce pneu a déjà été démonté."
        )

    current_installation.removed_reading = removed_reading
    current_installation.removal_reason = removal_reason

    if notes is not None:
        current_installation.notes = notes

    current_installation.full_clean()
    current_installation.save(
        update_fields=[
            "removed_reading",
            "removal_reason",
            "notes",
        ]
    )

    return current_installation


from .models import MaintenanceSetting, OilChange


def get_oil_change_status(vehicle):
    """
    Retourne le statut de la prochaine vidange du camion.
    """

    last_oil_change = (
        OilChange.objects
        .filter(vehicle=vehicle)
        .select_related("odometer_reading")
        .order_by(
            "-odometer_reading__reading_datetime",
            "-id"
        )
        .first()
    )

    if last_oil_change is None:
        return {
            "vehicle": vehicle,
            "last_oil_change": None,
            "last_change_km": None,
            "next_due_km": None,
            "current_km": None,
            "remaining_km": None,
            "status": "NO_HISTORY",
        }

    setting = MaintenanceSetting.get_solo()

    latest_reading = (
        vehicle.odometer_readings
        .order_by("-reading_datetime", "-id")
        .first()
    )

    last_change_km = last_oil_change.odometer_reading.odometer_km

    current_km = (
        latest_reading.odometer_km
        if latest_reading
        else last_change_km
    )

    return {
        "vehicle": vehicle,
        "last_oil_change": last_oil_change,
        "last_change_km": last_change_km,
        "current_km": current_km,
        **oil_schedule(last_change_km, current_km, setting),
    }


def oil_schedule(last_change_km, current_km, setting):
    next_due_km = (
        last_change_km + setting.oil_change_interval_km
    )

    remaining_km = next_due_km - current_km

    if remaining_km < 0:
        status = "OVERDUE"
    elif remaining_km == 0:
        status = "DUE"
    elif remaining_km <= setting.oil_change_warning_km:
        status = "WARNING"
    else:
        status = "NORMAL"

    return {
        "next_due_km": next_due_km,
        "remaining_km": remaining_km,
        "status": status,
    }
