
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.entry_services import entry_transaction, save_entry
from customers.models import Customer

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier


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
    notes=""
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

    if abs(new_index - current_index) != 1:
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


def save_assignment(instance, values):
    if instance.pk and (
        instance.booking_id != values["booking"].pk or instance.container_id != values["container"].pk
    ):
        raise ValidationError("La réaffectation d’un conteneur n’est pas autorisée.")
    return save_entry(instance, values)


def create_complete_dossier(
    *, dossier_reference, booking_reference, containers, customer_id=None, customer=None,
):
    """Existing IDs have been resolved to model instances by the input serializer."""
    if not containers:
        raise ValidationError({"containers": "Ajoutez au moins un conteneur."})
    with entry_transaction():
        client = customer_id or save_entry(Customer(), customer)
        dossier = save_entry(Dossier(), {"customer": client, "dossier_reference": dossier_reference})
        booking = save_entry(Booking(), {"dossier": dossier, "booking_reference": booking_reference})
        links = []
        for index, line in enumerate(containers):
            try:
                container = line.get("container_id") or save_entry(Container(), line["container"])
                links.append(save_assignment(BookingContainer(), {
                    "booking": booking, "container": container, "seal_number": line["seal_number"],
                }))
            except ValidationError as exc:
                raise ValidationError({f"containers.{index}": exc.messages}) from exc
    return client, dossier, booking, links
