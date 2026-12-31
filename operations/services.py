
from datetime import datetime
from functools import reduce
from operator import or_
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from fleet.models import Driver, Trailer, Vehicle
from logistics.models import BookingContainer, Container, DossierTransport
from logistics.services import change_container_status

from .models import DispatchItem, OperationHistory, TransportOperation


# Only these statuses reserve a vehicle, a driver and a trailer.
# PLANNED operations have no resources, and COMPLETED / CANCELLED
# operations have released them.
RESERVING_STATUSES = (
    TransportOperation.Status.ASSIGNED,
    TransportOperation.Status.IN_PROGRESS,
)


_Flow = TransportOperation.Flow
_Type = TransportOperation.OperationType
_Container = Container.Status

# (flow, operation_type) -> {event: (status required before, new status)}
# The container must have the required status for the event to happen,
# and it is moved to the new status in the same transaction.
# Combinations that are not listed never touch the container.
CONTAINER_STATUS_RULES = {
    # Empty container goes from the depot to the customer for loading.
    (_Flow.EXPORT, _Type.DELIVERY): {
        "start": (_Container.EMPTY_IN_STORAGE, _Container.OUT_FOR_LOADING),
    },
    # Loaded container goes from the customer to the port.
    (_Flow.EXPORT, _Type.PICKUP): {
        "start": (_Container.OUT_FOR_LOADING, _Container.LOADED),
        "complete": (_Container.LOADED, _Container.SHIPPED),
    },
}


def _apply_container_rule(operation, event, changed_by):
    """
    Move the container according to CONTAINER_STATUS_RULES.
    Returns (status_before, status_after), or (None, None) when the
    operation does not change the container for this event.
    """
    # Detailed dispatch records collection separately from the driver's departure.
    if operation.customer_requested_at and hasattr(operation, "dispatch_item"):
        return None, None
    rule = CONTAINER_STATUS_RULES.get(
        (operation.flow, operation.operation_type), {}
    ).get(event)

    if rule is None:
        return None, None

    required_status, new_status = rule

    container = (
        Container.objects
        .select_for_update()
        .get(pk=operation.container_id)
    )

    if container.status != required_status:
        raise ValidationError(
            f"Le conteneur {container.container_number} doit avoir le "
            f"statut « {Container.Status(required_status).label} » "
            f"(statut actuel : « {container.get_status_display()} »)."
        )

    change_container_status(
        container_id=container.pk,
        new_status=new_status,
        user=changed_by,
        notes=f"Opération {operation.bt_number}",
    )

    return required_status, new_status


def _operation_bt_number(operation):
    year = timezone.localtime(operation.created_at, ZoneInfo("Africa/Tunis")).year
    return f"BT-{year}-{operation.pk:06d}"


def create_operation(
    *,
    booking_container=None,
    flow,
    operation_type,
    planned_start_at,
    changed_by,
    departure="",
    destination="",
    rotations=1,
    customer_requested_at=None,
    dispatch_item=None,
):
    """Create a planned operation and its initial history as one transaction."""
    if not isinstance(booking_container, BookingContainer) or booking_container.pk is None:
        raise ValidationError({"booking_container": "Un conteneur de réservation est requis."})
    if type(rotations) is not int or rotations < 1:
        raise ValidationError({"rotations": "Le nombre de rotations doit être un entier positif."})
    if not isinstance(planned_start_at, datetime):
        raise ValidationError({"planned_start_at": "Date et heure de début invalides."})

    try:
        with transaction.atomic():
            try:
                # A joined read can retain the pre-wait booking reference.
                # Load related rows lazily after the link lock is acquired.
                booking_container = (
                    BookingContainer.objects
                    .select_for_update(of=("self",))
                    .get(pk=booking_container.pk)
                )
            except BookingContainer.DoesNotExist as exc:
                raise ValidationError({
                    "booking_container": "Le conteneur de réservation sélectionné n'existe plus."
                }) from exc

            if dispatch_item is not None:
                valid = DispatchItem.objects.filter(pk=dispatch_item.pk, booking_container=booking_container,
                                                    approved_at__isnull=False)
                if operation_type == "TRANSFER":
                    valid = valid.filter(load__sent_at__isnull=False, stage="PARKED", park_operation=None,
                                         operation__status="COMPLETED", operation__flow=flow)
                else:
                    valid = valid.filter(load__sent_at=None, operation=None)
                if not valid.exists():
                    raise ValidationError("Validation de transport invalide.")
            elif DispatchItem.objects.filter(booking_container=booking_container).exists():
                raise ValidationError("Ce conteneur est déjà pris en charge par la planification.")
            elif DossierTransport.objects.filter(
                dossier__booking__pk=booking_container.booking_id, flow="IMPORT"
            ).exists() and not booking_container.transport_operations.exists():
                raise ValidationError("Validez le premier trajet import dans le programme des voyages.")
            if customer_requested_at is None and TransportOperation.objects.filter(
                booking_container=booking_container, customer_requested_at__isnull=False,
                status=TransportOperation.Status.PLANNED,
            ).exists():
                raise ValidationError("Un BT export est déjà en attente de validation pour cette réservation.")
            operation = TransportOperation(
                bt_number=f"TMP-{uuid4().hex}",
                booking_container=booking_container,
                container=booking_container.container,
                flow=flow,
                operation_type=operation_type,
                planned_start_at=planned_start_at,
                customer_requested_at=customer_requested_at,
                status=TransportOperation.Status.PLANNED,
                departure=departure,
                destination=destination,
                rotations=rotations,
            )
            operation.full_clean()
            operation.save(force_insert=True)

            # Both the primary key and created_at are assigned by the first save.
            operation.bt_number = _operation_bt_number(operation)
            operation.full_clean()
            operation.save(update_fields=["bt_number", "updated_at"])
            OperationHistory.objects.create(
                operation=operation,
                previous_status=None,
                new_status=operation.status,
                changed_by=changed_by,
                container_status_before=None,
                container_status_after=None,
            )
            return operation
    except IntegrityError as exc:
        # PostgreSQL may detect a concurrent duplicate after full_clean().
        cause = exc.__cause__
        if (
            getattr(cause, "sqlstate", None) == "23505"
            and cause.diag.table_name == TransportOperation._meta.db_table
            and cause.diag.constraint_name == "operations_transport_operation_bt_number_key"
        ):
            raise ValidationError({"bt_number": "Ce numéro de BT existe déjà."}) from exc
        raise


def find_resource_conflicts(
    *,
    start,
    end,
    vehicle=None,
    driver=None,
    trailer=None,
    exclude_operation_id=None,
):
    """
    Return the operations that reserve the same vehicle, driver or trailer
    during [start, end).

    Two periods overlap when each one starts before the other ends, so an
    operation that ends exactly when another one starts is not a conflict.
    Operations without planned_end_at (created before the workflow
    existed) are ignored.
    """
    resource_filters = []

    if vehicle is not None:
        resource_filters.append(Q(vehicle=vehicle))
    if driver is not None:
        resource_filters.append(Q(driver=driver))
    if trailer is not None:
        resource_filters.append(Q(trailer=trailer))

    if not resource_filters:
        return TransportOperation.objects.none()

    conflicts = TransportOperation.objects.filter(
        reduce(or_, resource_filters),
        status__in=RESERVING_STATUSES,
        planned_end_at__isnull=False,
        planned_start_at__lt=end,
        planned_end_at__gt=start,
    )

    if exclude_operation_id is not None:
        conflicts = conflicts.exclude(pk=exclude_operation_id)

    return conflicts


@transaction.atomic
def assign_resources(
    operation_id,
    *,
    vehicle,
    driver,
    planned_end_at,
    planned_start_at=None,
    trailer=None,
    changed_by=None,
    notes="",
):
    """
    PLANNED -> ASSIGNED: set vehicle, driver, optional trailer and the
    planned end, after checking that none of them is already reserved
    during the same period.
    """
    item = DispatchItem.objects.select_related("load").filter(operation_id=operation_id).first()
    locked = TransportOperation.objects.select_for_update()
    if item and item.load.sent_at:
        trips = list(locked.filter(dispatch_item__load_id=item.load_id).order_by("pk"))
    else:
        trips = [locked.get(pk=operation_id)]
    if (not item or not item.load.sent_at) and trips[0].customer_requested_at is not None:
        raise ValidationError("Ce rendez-vous export attend la validation du planificateur.")
    if any(trip.status != TransportOperation.Status.PLANNED for trip in trips):
        raise ValidationError(
            "Seule une opération planifiée peut être affectée."
        )

    if planned_start_at is not None:
        for trip in trips:
            trip.planned_start_at = planned_start_at
    if any(planned_end_at <= trip.planned_start_at for trip in trips):
        raise ValidationError(
            "La date de fin prévue doit être postérieure "
            "à la date de début."
        )

    # Lock the resources in a fixed order. Two dispatchers assigning the
    # same truck at the same time are serialized here, so the conflict
    # check below cannot be bypassed by a race condition.
    Vehicle.objects.select_for_update().get(pk=vehicle.pk)
    if not Driver.objects.select_for_update().get(pk=driver.pk).is_active:
        raise ValidationError("Ce chauffeur est archivé. Choisissez un chauffeur actif.")
    if trailer is not None:
        Trailer.objects.select_for_update().get(pk=trailer.pk)

    conflicts = find_resource_conflicts(
        start=min(trip.planned_start_at for trip in trips),
        end=planned_end_at,
        vehicle=vehicle,
        driver=driver,
        trailer=trailer,
        exclude_operation_id=operation_id,
    )

    messages = []
    for other in conflicts:
        if other.vehicle_id == vehicle.pk:
            messages.append(
                f"Camion {vehicle} déjà affecté à l'opération "
                f"{other.bt_number} sur cette période."
            )
        if other.driver_id == driver.pk:
            messages.append(
                f"Chauffeur {driver} déjà affecté à l'opération "
                f"{other.bt_number} sur cette période."
            )
        if trailer is not None and other.trailer_id == trailer.pk:
            messages.append(
                f"Remorque {trailer} déjà affectée à l'opération "
                f"{other.bt_number} sur cette période."
            )

    if messages:
        raise ValidationError(messages)

    for trip in trips:
        _save_assignment(trip, vehicle, driver, trailer, planned_end_at, changed_by, notes)
    return next(trip for trip in trips if trip.pk == operation_id)


def _save_assignment(operation, vehicle, driver, trailer, planned_end_at, changed_by, notes):
    previous_status = operation.status

    operation.vehicle = vehicle
    operation.driver = driver
    operation.trailer = trailer
    operation.planned_end_at = planned_end_at
    operation.status = TransportOperation.Status.ASSIGNED
    operation.full_clean()
    operation.save(
        update_fields=[
            "vehicle",
            "driver",
            "trailer",
            "planned_start_at",
            "planned_end_at",
            "status",
            "updated_at",
        ]
    )

    OperationHistory.objects.create(
        operation=operation,
        previous_status=previous_status,
        new_status=operation.status,
        changed_by=changed_by,
        notes=notes,
    )

    return operation


def _transition(
    operation_id,
    *,
    allowed_from,
    new_status,
    error_message,
    changed_by,
    notes,
    container_event=None,
    **changes,
):
    """
    Move an operation to a new status, apply the given field changes,
    validate everything, move the container when a rule applies, and
    record the change in OperationHistory.
    Must be called inside a transaction.
    """
    operation = (
        TransportOperation.objects
        .select_for_update()
        .get(pk=operation_id)
    )

    if operation.status not in allowed_from:
        raise ValidationError(error_message)

    previous_status = operation.status

    for field, value in changes.items():
        setattr(operation, field, value)
    operation.status = new_status

    operation.full_clean()

    container_before, container_after = (None, None)
    if container_event:
        container_before, container_after = _apply_container_rule(
            operation, container_event, changed_by
        )

    operation.save(update_fields=[*changes, "status", "updated_at"])

    OperationHistory.objects.create(
        operation=operation,
        previous_status=previous_status,
        new_status=new_status,
        container_status_before=container_before,
        container_status_after=container_after,
        changed_by=changed_by,
        notes=notes,
    )

    return operation


@transaction.atomic
def start_operation(
    operation_id,
    *,
    started_at=None,
    changed_by=None,
    notes="",
):
    """ASSIGNED -> IN_PROGRESS. started_at defaults to now."""
    return _transition(
        operation_id,
        allowed_from=(TransportOperation.Status.ASSIGNED,),
        new_status=TransportOperation.Status.IN_PROGRESS,
        error_message="Seule une opération affectée peut être démarrée.",
        changed_by=changed_by,
        notes=notes,
        container_event="start",
        actual_started_at=started_at or timezone.now(),
    )


@transaction.atomic
def complete_operation(
    operation_id,
    *,
    ended_at=None,
    changed_by=None,
    notes="",
):
    """IN_PROGRESS -> COMPLETED. ended_at defaults to now."""
    return _transition(
        operation_id,
        allowed_from=(TransportOperation.Status.IN_PROGRESS,),
        new_status=TransportOperation.Status.COMPLETED,
        error_message="Seule une opération en cours peut être terminée.",
        changed_by=changed_by,
        notes=notes,
        container_event="complete",
        actual_ended_at=ended_at or timezone.now(),
    )


@transaction.atomic
def cancel_operation(
    operation_id,
    *,
    changed_by=None,
    notes="",
):
    """
    PLANNED or ASSIGNED -> CANCELLED. Resources stay on the record for
    history, but a cancelled operation no longer reserves them.
    An operation that is already in progress cannot be cancelled in V1.
    """
    return _transition(
        operation_id,
        allowed_from=(
            TransportOperation.Status.PLANNED,
            TransportOperation.Status.ASSIGNED,
        ),
        new_status=TransportOperation.Status.CANCELLED,
        error_message=(
            "Seule une opération planifiée ou affectée peut être annulée."
        ),
        changed_by=changed_by,
        notes=notes,
    )
