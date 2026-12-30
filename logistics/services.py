
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.entry_services import entry_transaction, save_entry
from customers.models import Customer

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier, DossierTransport


STATUS_ORDER = [
    Container.Status.EMPTY_IN_STORAGE,
    Container.Status.OUT_FOR_LOADING,
    Container.Status.LOADED,
    Container.Status.SHIPPED,
]


@transaction.atomic
def change_container_status(
    *,
    container_id,
    new_status,
    user=None,
    notes="",
    dispatch_event=None,
):
    """
    Change a container status to an adjacent status.
    Forward and backward transitions are allowed.
    Every successful change is recorded in ContainerMovement.
    """

    try:
        container = (
            Container.objects
            .select_for_update()
            .get(pk=container_id)
        )
    except Container.DoesNotExist:
        raise ValidationError("Le conteneur n'existe pas.")

    if new_status not in Container.Status.values:
        raise ValidationError("Le nouveau statut est invalide.")

    if container.status not in STATUS_ORDER:
        raise ValidationError(
            "Le statut actuel du conteneur est invalide."
        )

    current_index = STATUS_ORDER.index(container.status)
    new_index = STATUS_ORDER.index(new_status)

    if current_index == new_index:
        raise ValidationError(
            "Le conteneur possède déjà ce statut."
        )

    # Reusing a shipped container and returning an empty import are cycle boundaries.
    cycle = (dispatch_event, container.status, new_status) in {
        ("COLLECTED", "SHIPPED", "OUT_FOR_LOADING"),
        ("FROM_PORT", "EMPTY_IN_STORAGE", "LOADED"),
        ("RETURNED", "LOADED", "EMPTY_IN_STORAGE"),
    }
    if abs(new_index - current_index) != 1 and not cycle:
        raise ValidationError(
            "Transition non autorisée. "
            "Le changement doit se faire vers un statut adjacent."
        )

    previous_status = container.status

    container.status = new_status
    container.status_updated_at = timezone.now()
    container.save(
        update_fields=["status", "status_updated_at"]
    )

    movement = ContainerMovement.objects.create(
        container=container,
        previous_status=previous_status,
        new_status=new_status,
        created_by=user,
        notes=notes
    )

    return movement


def check_operations(links, *, container_id=None):
    from operations.models import TransportOperation

    operations = TransportOperation.objects
    if operations.filter(booking_container_id__in=links).exists() or (
        container_id and operations.filter(container_id=container_id).exists()
    ):
        raise ValidationError("Modification impossible. Un bon de transport a déjà été créé.")


def lock_booking(booking_id):
    # Serialize membership changes, then synchronize with create_operation.
    if not Booking.objects.select_for_update().filter(pk=booking_id).exists():
        raise ValidationError("Booking introuvable. Actualisez la fiche.")
    links = {row.pk: row for row in BookingContainer.objects.select_for_update()
             .filter(booking_id=booking_id).order_by("pk")}
    check_operations(links)
    return links


def save_dossier(instance, values):
    if instance.pk:
        if instance.customer_id != values["customer"].pk:
            raise ValidationError("Le client du dossier ne peut pas être remplacé.")
        booking = Booking.objects.filter(dossier=instance).first()
        if booking:
            lock_booking(booking.pk)
    return save_entry(instance, values)


def save_booking(instance, values):
    if instance.pk:
        if instance.dossier_id != values["dossier"].pk:
            raise ValidationError("Le dossier du booking ne peut pas être remplacé.")
        lock_booking(instance.pk)
    return save_entry(instance, values)


def save_container(instance, values):
    if instance.pk:
        bookings = BookingContainer.objects.filter(container=instance).values("booking_id")
        links = list(BookingContainer.objects.select_for_update().filter(
            booking_id__in=bookings
        ).order_by("pk").values_list("pk", flat=True))
        check_operations(links, container_id=instance.pk)
    return save_entry(instance, values)


def correct_dossier(dossier, *, dossier_reference, booking_id, booking_reference=None, seals, original=None):
    """Caller holds the dossier row lock throughout the entry transaction."""
    booking = Booking.objects.select_for_update().filter(dossier=dossier).first()
    if (booking.pk if booking else None) != booking_id:
        raise ValidationError("Le booking a changé. Actualisez la fiche.")
    if bool(booking) != bool(booking_reference):
        raise ValidationError("Vérifiez la référence du booking.")
    links = lock_booking(booking.pk) if booking else {}
    conflict = "Cette fiche a été modifiée. Actualisez-la avant de réessayer."
    if original and (
        original["dossier_reference"] != dossier.dossier_reference
        or original["booking_reference"] != (booking.booking_reference if booking else None)
    ):
        raise ValidationError(conflict)
    save_entry(dossier, {"dossier_reference": dossier_reference})
    if booking:
        save_entry(booking, {"booking_reference": booking_reference})
    for seal in seals:
        link = links.pop(seal["id"], None)
        if not link:
            raise ValidationError("Conteneur inconnu ou répété. Actualisez la fiche.")
        if "original" in seal and seal["original"] != link.seal_number:
            raise ValidationError(conflict)
        save_entry(link, {"seal_number": seal["seal_number"]})


def save_assignment(instance, values):
    if instance.pk and (
        instance.booking_id != values["booking"].pk or instance.container_id != values["container"].pk
    ):
        raise ValidationError("La réaffectation d’un conteneur n’est pas autorisée.")
    links = lock_booking(values["booking"].pk)
    if instance.pk:
        if instance.pk not in links:
            raise ValidationError("Cette affectation n’existe plus.")
        instance = links[instance.pk]
    return save_entry(instance, values)


def create_complete_dossier(
    *, dossier_reference, booking_reference, containers, customer_id=None, customer=None, transport=None,
):
    """Existing IDs have been resolved to model instances by the input serializer."""
    if transport and transport["flow"] == DossierTransport.Flow.EXPORT:
        if containers:
            raise ValidationError({"containers": "Les numéros seront saisis lors de la coordination export."})
    elif not containers:
        raise ValidationError({"containers": "Ajoutez au moins un conteneur."})
    with entry_transaction():
        client = customer_id or save_entry(Customer(), customer)
        dossier = save_entry(Dossier(), {"customer": client, "dossier_reference": dossier_reference})
        if transport:
            details = dict(transport)
            if details["flow"] == DossierTransport.Flow.IMPORT:
                details["expected_quantity"] = len(containers)
            save_entry(DossierTransport(dossier=dossier), details)
        booking = save_entry(Booking(), {"dossier": dossier, "booking_reference": booking_reference})
        links = []
        for index, line in enumerate(containers):
            try:
                container = line.get("container_id") or save_entry(Container(), line["container"])
                links.append(save_entry(BookingContainer(), {
                    "booking": booking, "container": container, "seal_number": line["seal_number"],
                }))
            except ValidationError as exc:
                raise ValidationError({f"containers.{index}": exc.messages}) from exc
    return client, dossier, booking, links
