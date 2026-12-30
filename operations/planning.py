"""Planning decisions are separate from the execution status of a BT."""
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from logistics.models import BookingContainer
from .models import DispatchItem, DispatchLoad, TransportOperation
from .services import create_operation


def size_label(link):
    return link.container.container_type.strip() or link.booking.dossier.transport.container_type.strip()


def is_twenty(link):
    return bool(re.match(r"^20(?!\d)", size_label(link)))


def eligible_links():
    from django.db.models import Q

    return BookingContainer.objects.filter(dispatch_item__isnull=True).filter(
        Q(booking__dossier__transport__flow="EXPORT",
          transport_operations__customer_requested_at__isnull=False,
          transport_operations__status="PLANNED") |
        Q(booking__dossier__transport__flow="IMPORT", transport_operations__isnull=True)
    ).select_related("booking__dossier__customer", "booking__dossier__transport", "container")


@transaction.atomic
def prepare_load(*, selections, priority, route):
    ids = [row["id"] for row in selections]
    if len(set(ids)) != len(ids) or len(ids) not in (1, 2):
        raise ValidationError("Sélectionnez un ou deux conteneurs distincts.")
    links = list(eligible_links().select_for_update(of=("self",)).filter(pk__in=ids).order_by("pk"))
    if len(links) != len(ids) or DispatchItem.objects.filter(booking_container_id__in=ids).exists():
        raise ValidationError("Sélection indisponible. Actualisez le programme.")
    if len(links) == 2 and (
        not all(is_twenty(link) for link in links)
        or len({link.container_id for link in links}) != 2
        or len({link.booking.dossier.transport.flow for link in links}) != 1
    ):
        raise ValidationError("Le groupage exige deux conteneurs de 20 pieds distincts du même flux.")
    load = DispatchLoad(priority=priority, route=route)
    load.full_clean()
    load.save()
    snapshots = {row["id"]: row["appointment"] for row in selections}
    for link in links:
        details = link.booking.dossier.transport
        operations = link.transport_operations.select_for_update()
        operation = None
        if details.flow == "EXPORT":
            operation = operations.filter(status="PLANNED", customer_requested_at__isnull=False).first()
            if not operation or operation.customer_requested_at != snapshots[link.pk]:
                raise ValidationError("Le rendez-vous a changé. Actualisez le programme.")
        elif operations.exists() or details.vessel_at != snapshots[link.pk]:
            raise ValidationError("Le dossier import a changé. Actualisez le programme.")
        item = DispatchItem(load=load, booking_container=link, operation=operation)
        item.full_clean()
        item.save()
    return load


def pending_load(pk):
    load = DispatchLoad.objects.select_for_update().filter(pk=pk, sent_at=None).first()
    if not load:
        raise ValidationError("Ce voyage a déjà été envoyé ou retiré. Actualisez le programme.")
    return load


@transaction.atomic
def change_priority(pk, priority):
    load = pending_load(pk)
    load.priority = priority
    load.full_clean()
    load.save(update_fields=["priority"])
    return load


@transaction.atomic
def release_draft(pk):
    # Only the draft and its temporary memberships are discarded. Keep every BT.
    load = pending_load(pk)
    load.delete()


@transaction.atomic
def approve_container(pk, item_id, user):
    load = pending_load(pk)
    items = list(load.items.order_by("booking_container_id"))
    target = next((row for row in items if row.pk == item_id), None)
    if not target or target.approved_at:
        raise ValidationError("Ce conteneur ne peut pas être validé à nouveau.")
    links = {row.pk: row for row in BookingContainer.objects.select_for_update(of=("self",))
             .filter(dispatch_item__load=load).select_related("booking__dossier__transport").order_by("pk")}
    now = timezone.now()
    target.approved_at, target.approved_by = now, user
    target.save(update_fields=["approved_at", "approved_by"])
    if any(not row.approved_at for row in items):
        return load
    for row in items:
        link = links[row.booking_container_id]
        details = link.booking.dossier.transport
        if details.flow == "IMPORT":
            if link.transport_operations.exists():
                raise ValidationError("Un BT existe déjà pour cette livraison.")
            row.operation = create_operation(
                booking_container=link, flow="IMPORT", operation_type="DELIVERY",
                planned_start_at=details.vessel_at, destination=details.customer_location,
                changed_by=user, dispatch_item=row,
            )
            row.save(update_fields=["operation"])
        elif not TransportOperation.objects.select_for_update().filter(
            pk=row.operation_id, booking_container=link, status="PLANNED",
        ).first():
            raise ValidationError("Le BT export n’est plus disponible.")
    load.sent_at = now
    load.save(update_fields=["sent_at"])
    return load
