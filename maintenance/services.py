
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
