from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404

from core.entry_services import save_entry
from operations.models import TransportOperation
from operations.services import RESERVING_STATUSES
from .models import Driver


def reservations(driver_id):
    return TransportOperation.objects.filter(driver_id=driver_id, status__in=RESERVING_STATUSES)


def driver_directory():
    return Driver.objects.annotate(
        reserved=Exists(reservations(OuterRef("pk")))
    ).order_by("full_name", "pk")


@transaction.atomic
def register_driver(full_name, phone=""):
    matches = Driver.objects.filter(full_name__iexact=full_name, phone=phone)
    if matches.filter(is_active=False).exists():
        raise ValidationError("Ce chauffeur est archivé. Réactivez sa fiche dans les archives.")
    if matches.exists():
        raise ValidationError("Ce chauffeur existe déjà. Vérifiez le nom et le téléphone.")
    return save_entry(Driver(), {"full_name": full_name, "phone": phone})


@transaction.atomic
def set_driver_active(pk, active):
    driver = get_object_or_404(Driver.objects.select_for_update(), pk=pk)
    if not active and reservations(driver.pk).exists():
        raise ValidationError("Archivage impossible. Ce chauffeur a un voyage affecté ou en cours.")
    return save_entry(driver, {"is_active": active})
