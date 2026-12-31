from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from fleet.models import Driver, Trailer, Vehicle
from logistics.models import Container
from logistics.services import change_container_status
from maintenance.models import MaintenanceIntervention
from .models import DispatchEvent, DispatchItem, DispatchLoad, DriverBonus, TransportOperation
from .services import assign_resources, complete_operation, create_operation, start_operation


LABELS = {
    "READY": "À affecter", "ASSIGNED": "Affecté", "TO_DEPOT": "En route vers le dépôt",
    "COLLECTED": "Vide récupéré", "FROM_PORT": "Plein récupéré au port",
    "TO_CLIENT": "En route vers le client", "AT_CLIENT": "Chez le client",
    "LOADING": "En chargement", "LOADED": "Chargé", "UNLOADING": "En déchargement",
    "UNLOADED": "Déchargé", "TO_PARK": "En route vers le parc", "PARKED": "Au parc HTRI",
    "TO_PORT": "En route vers le port", "DELIVERED": "Livré au port",
    "RETURNING": "Retour du vide", "RETURNED": "Vide restitué",
}
FINAL = ("RETURNED", "DELIVERED")


def park_filters():
    via_park = Q(route_override="PARK") | Q(route_override="", load__route="PARK")
    return {
        "park": Q(stage="PARKED"),
        "incoming": Q(stage="TO_PARK"),
        "planned": via_park & Q(parked_at__isnull=True) & ~Q(stage__in=(*FINAL, "TO_PARK", "PARKED")),
    }


def current(item):
    return item.park_operation or item.operation


def stage(item):
    if item.stage:
        return item.stage
    return "ASSIGNED" if item.operation.status == "ASSIGNED" else "READY"


def route(item):
    return item.route_override or item.load.route


def can_reroute(item):
    outbound = item.operation.flow == "EXPORT"
    allowed = ("READY", "ASSIGNED", "TO_PARK")
    if outbound:
        allowed += ("TO_DEPOT", "COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED", "TO_PORT")
    else:
        allowed += ("FROM_PORT", "TO_CLIENT")
    return not item.parked_at and stage(item) in allowed


def next_stage(item):
    step = stage(item)
    outbound = item.operation.flow == "EXPORT"
    via = route(item) == "PARK" and not item.parked_at
    if step == "PARKED":
        if not item.park_operation or item.park_operation.status != "ASSIGNED":
            return None
        return "TO_PORT" if outbound else "TO_CLIENT"
    return {
        "ASSIGNED": "TO_DEPOT" if outbound else "FROM_PORT",
        "TO_DEPOT": "COLLECTED", "COLLECTED": "TO_CLIENT",
        "FROM_PORT": "TO_PARK" if via else "TO_CLIENT",
        "TO_CLIENT": "AT_CLIENT", "AT_CLIENT": "LOADING" if outbound else "UNLOADING",
        "LOADING": "LOADED", "LOADED": "TO_PARK" if via else "TO_PORT",
        "TO_PARK": "PARKED", "TO_PORT": "DELIVERED", "UNLOADING": "UNLOADED",
        "UNLOADED": "RETURNING", "RETURNING": "RETURNED",
    }.get(step)


def sent_items():
    return DispatchItem.objects.filter(load__sent_at__isnull=False, approved_at__isnull=False,
                                       operation__isnull=False).select_related(
        "load", "booking_container__booking__dossier__customer", "booking_container__booking__dossier__transport",
        "booking_container__container", "operation__driver", "operation__vehicle", "operation__trailer",
        "park_operation__driver", "park_operation__vehicle", "park_operation__trailer",
    ).order_by("load__priority", "load_id", "pk")


def lock_item(pk):
    item = sent_items().select_for_update(of=("self",)).filter(pk=pk).first()
    if not item:
        raise ValidationError("Conteneur non transmis ou introuvable.")
    return item


def log(item, user, text):
    DispatchEvent.objects.create(item=item, operation=current(item), recorded_by=user, description=text)


def unavailable(start, end):
    if end <= start:
        raise ValidationError("La fin doit suivre le début du créneau.")
    now = timezone.now()
    busy = TransportOperation.objects.filter(status__in=["ASSIGNED", "IN_PROGRESS"]).filter(
        Q(planned_start_at__lt=end, planned_end_at__gt=start) |
        Q(status="IN_PROGRESS", planned_end_at__lte=now) |
        Q(status="IN_PROGRESS", actual_started_at__lt=end, planned_end_at__gt=start) |
        Q(planned_end_at=None)
    )
    blocked = {"driver": {}, "vehicle": {}, "trailer": {}}
    for trip in busy:
        for key in blocked:
            pk = getattr(trip, key + "_id")
            if pk:
                blocked[key][pk] = f"{trip.get_status_display()} · {trip.bt_number}"
    repairs = MaintenanceIntervention.objects.filter(
        status__in=["OPEN", "IN_PROGRESS"], intervention_date__lte=timezone.localdate(end - timedelta(microseconds=1))
    )
    for repair in repairs:
        for key in ("vehicle", "trailer"):
            pk = getattr(repair, key + "_id")
            if pk:
                blocked[key][pk] = "Maintenance · " + repair.reference
    return blocked


def availability(start, end):
    blocked = unavailable(start, end)
    result = {}
    for key, model, name in (("driver", Driver, "full_name"), ("vehicle", Vehicle, "registration_number"),
                             ("trailer", Trailer, "registration_number")):
        rows = model.objects.order_by(name, "pk")
        if key == "driver":
            rows = rows.filter(is_active=True)
        entries = [{"id": row.pk, "label": getattr(row, name), "reason": blocked[key].get(row.pk),
                    **({"phone": row.phone} if key == "driver" else {})} for row in rows]
        result[key] = {"total": len(entries), "available": sum(not row["reason"] for row in entries),
                       "maintenance": sum(reason.startswith("Maintenance") for reason in blocked[key].values()),
                       "entries": entries}
    return result


def lock_resources(driver, vehicle, trailer, start, end):
    for resource in (vehicle, driver, trailer):
        type(resource).objects.select_for_update().get(pk=resource.pk)
    blocked = unavailable(start, end)
    for key, resource in (("vehicle", vehicle), ("driver", driver), ("trailer", trailer)):
        if resource.pk in blocked[key]:
            raise ValidationError(f"{resource} indisponible : {blocked[key][resource.pk]}")


def check_departure(item, op):
    # A prior job can overrun its reservation, even if both bookings were valid.
    for resource in (op.vehicle, op.driver, op.trailer):
        if resource:
            type(resource).objects.select_for_update().get(pk=resource.pk)
    conflict = Q(vehicle_id=op.vehicle_id) | Q(driver_id=op.driver_id) | Q(container_id=op.container_id)
    if op.trailer_id:
        conflict |= Q(trailer_id=op.trailer_id)
    active = TransportOperation.objects.filter(conflict, status="IN_PROGRESS")
    if not item.park_operation_id:
        active = active.exclude(dispatch_item__load_id=item.load_id)
    if active.exists():
        raise ValidationError("Une ressource est encore en voyage.")
    repair = Q(vehicle_id=op.vehicle_id)
    if op.trailer_id:
        repair |= Q(trailer_id=op.trailer_id)
    if MaintenanceIntervention.objects.filter(
        repair, status__in=["OPEN", "IN_PROGRESS"], intervention_date__lte=timezone.localdate()
    ).exists():
        raise ValidationError("Une ressource est en maintenance.")


@transaction.atomic
def assign(pk, user, *, operation_id, driver, vehicle, trailer, start, end):
    load_id = sent_items().filter(pk=pk).values_list("load_id", flat=True).first()
    members = list(sent_items().filter(load_id=load_id).select_for_update(of=("self",)).order_by("pk"))
    item = next((row for row in members if row.pk == pk), None)
    if not item or current(item).pk != operation_id or current(item).status != "PLANNED":
        raise ValidationError("Affectation périmée. Actualisez la fiche.")
    if item.park_operation_id:
        members = [item]
        if start < item.parked_at:
            raise ValidationError("Départ antérieur à l’entrée au parc.")
    lock_resources(driver, vehicle, trailer, start, end)
    assign_resources(operation_id, driver=driver, vehicle=vehicle, trailer=trailer,
                     planned_start_at=start, planned_end_at=end, changed_by=user)
    for member in members:
        if not member.park_operation_id:
            member.stage = "ASSIGNED"
            member.save(update_fields=["stage"])
        log(member, user, "Affectation des ressources")


@transaction.atomic
def advance(pk, user, *, expected):
    item = lock_item(pk)
    op = current(item)
    step = next_stage(item)
    if not step or step != expected:
        raise ValidationError("Étape déjà effectuée ou non autorisée. Actualisez la fiche.")
    if op.status == "ASSIGNED":
        check_departure(item, op)
        start_operation(op.pk, changed_by=user)
    elif op.status != "IN_PROGRESS":
        raise ValidationError("Cette opération ne peut pas avancer.")
    physical = {"COLLECTED": "OUT_FOR_LOADING", "FROM_PORT": "LOADED",
                "LOADED": "LOADED", "DELIVERED": "SHIPPED", "RETURNED": "EMPTY_IN_STORAGE"}.get(step)
    if physical:
        container = Container.objects.select_for_update().get(pk=op.container_id)
        if container.status != physical:
            change_container_status(container_id=container.pk, new_status=physical, user=user,
                                    dispatch_event=step, notes=f"{op.bt_number} · {LABELS[step]}")
    if step == "PARKED" or step in FINAL:
        complete_operation(op.pk, changed_by=user)
    item.stage = step
    if step == "PARKED":
        item.parked_at = timezone.now()
    item.save(update_fields=["stage", "parked_at"])
    log(item, user, LABELS[step])


@transaction.atomic
def reroute(pk, user, *, destination):
    item = lock_item(pk)
    if not can_reroute(item) or destination == route(item):
        raise ValidationError("Ce changement de trajet n’est plus possible.")
    item.route_override = destination
    if item.stage == "TO_PARK":
        item.stage = "TO_PORT" if item.operation.flow == "EXPORT" else "TO_CLIENT"
    elif item.stage == "TO_PORT" or (item.stage == "TO_CLIENT" and item.operation.flow == "IMPORT"):
        item.stage = "TO_PARK"
    item.save(update_fields=["route_override", "stage"])
    log(item, user, "Nouveau trajet · " + item.get_route_override_display())


@transaction.atomic
def schedule_exit(pk, user, *, departure):
    item = lock_item(pk)
    if item.stage != "PARKED" or item.park_operation_id or departure < item.parked_at:
        raise ValidationError("Sortie déjà programmée ou date antérieure à l’entrée au parc.")
    item.park_operation = create_operation(
        booking_container=item.booking_container, flow=item.operation.flow, operation_type="TRANSFER",
        departure="Parc HTRI", destination="Port" if item.operation.flow == "EXPORT" else item.operation.destination,
        planned_start_at=departure, changed_by=user, dispatch_item=item,
    )
    item.save(update_fields=["park_operation"])
    log(item, user, "Sortie programmée · " + timezone.localtime(departure).strftime("%d/%m/%Y %H:%M"))


@transaction.atomic
def record_bonus(pk, user, *, operation_id, date, amount, reason, request_id):
    item = lock_item(pk)
    trip = next((op for op in (item.operation, item.park_operation) if op and op.pk == operation_id), None)
    if not trip or not trip.driver_id or trip.status not in ("ASSIGNED", "IN_PROGRESS", "COMPLETED"):
        raise ValidationError("Sélectionnez un voyage avec chauffeur.")
    values = dict(operation=trip, driver=trip.driver, date=date, amount=amount, reason=reason, recorded_by=user)
    bonus, created = DriverBonus.objects.get_or_create(request_id=request_id, defaults=values)
    if not created and any(getattr(bonus, key) != value for key, value in values.items()):
        raise ValidationError("Cette demande de prime a déjà été traitée.")


def weekly_report(day):
    start = day - timedelta(days=day.weekday())
    end = start + timedelta(days=6)
    bonuses = DriverBonus.objects.filter(date__range=(start, end)).select_related(
        "driver", "operation__container").order_by("driver__full_name", "driver_id", "date", "pk")
    drivers = {}
    total = Decimal("0.000")
    for row in bonuses:
        driver = drivers.setdefault(row.driver_id, {"id": row.driver_id, "driver": row.driver.full_name,
                                                    "total": Decimal("0.000"), "entries": []})
        driver["total"] += row.amount
        total += row.amount
        driver["entries"].append({"id": row.pk, "date": row.date, "reason": row.reason, "amount": str(row.amount),
                                  "bt": row.operation.bt_number, "container": row.operation.container.container_number})
    for driver in drivers.values():
        driver["total"] = str(driver["total"])
        driver["count"] = len(driver["entries"])
    return {"start": start, "end": end, "total": str(total), "drivers": list(drivers.values())}
