from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from inventory.models import InventoryArticle, InventoryCategory, StockMovement, Supplier, UnitOfMeasure
from maintenance.models import MaintenanceCostLine, Tire, TireInstallation, TireType
from .entries import ENTRIES, record
from .expenses import monthly_costs, current_status
from .models import Driver, Vehicle
from .permissions import CanReadFleetMonitoring


def options(rows):
    return [(obj.pk, str(obj)) for obj in rows]


class Costs(APIView):
    permission_classes = [CanReadFleetMonitoring]

    def get(self, request):
        month = request.query_params.get("month", timezone.localdate().strftime("%Y-%m"))
        try:
            start = date.fromisoformat(month + "-01")
            if start.year == 9999 or start.isoformat()[:7] != month:
                raise ValueError
        except ValueError:
            raise serializers.ValidationError({"month": "Mois invalide (AAAA-MM)."})
        data = current_status()
        mounted = TireInstallation.objects.filter(removed_reading=None).values("tire_id")
        data["choices"] = {
            "vehicle": options(Vehicle.objects.all()),
            "driver": options(Driver.objects.all()),
            "vendor": options(Supplier.objects.filter(is_active=True)),
            "unit": options(UnitOfMeasure.objects.filter(is_active=True)),
            "category": options(InventoryCategory.objects.filter(is_active=True)),
            "article": options(InventoryArticle.objects.filter(is_active=True)),
            "tire_type": options(TireType.objects.all()),
            "tire": options(Tire.objects.exclude(pk__in=mounted).select_related("tire_type")),
            "position": TireInstallation.Position.choices,
            "cost_type": MaintenanceCostLine.CostType.choices,
            "installation": [(t["id"], f'{t["vehicle"]} · {t["code"]} · {t["position"]}') for t in data["tires"]],
            "line": [(p["id"], f'{p["label"]} · {p["remaining"]} {p["unit"]}') for p in data["deliveries"]],
        }
        moves = StockMovement.objects.filter(
            movement_date__year=start.year, movement_date__month=start.month
        ).select_related("article__unit")
        data["moves"] = [dict(day=timezone.localdate(m.movement_date), name=str(m.article),
                              kind=m.get_movement_type_display(), quantity=f"{m.quantity} {m.article.unit.code}",
                              notes=m.notes) for m in moves]
        return Response(dict(month=month, **monthly_costs(start), **data))


class Entry(APIView):
    permission_classes = [CanReadFleetMonitoring]

    def post(self, request, kind):
        if kind not in ENTRIES:
            raise NotFound()
        try:
            obj = record(ENTRIES[kind], request.data)
        except ValidationError as exc:
            raise serializers.ValidationError(getattr(exc, "message_dict", {"non_field_errors": exc.messages}))
        except IntegrityError:
            raise serializers.ValidationError({"non_field_errors": "Doublon ou conflit. Actualisez les données."})
        return Response({"id": obj.pk}, status=201)
