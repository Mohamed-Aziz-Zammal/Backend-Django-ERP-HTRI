
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Container, ContainerMovement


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
