from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from .models import (
    Purchase,
    PurchaseLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    StockMovement,
)

@transaction.atomic
def confirm_purchase_receipt(receipt_id):
    receipt = (
        PurchaseReceipt.objects
        .select_for_update()
        .select_related("purchase")
        .get(pk=receipt_id)
    )

    if receipt.status != PurchaseReceipt.Status.DRAFT:
        raise ValidationError(
            "Seule une réception en brouillon peut être confirmée."
        )

    purchase = (
        Purchase.objects
        .select_for_update()
        .get(pk=receipt.purchase_id)
    )

    if purchase.status != Purchase.Status.VALIDATED:
        raise ValidationError(
            "La facture doit être validée avant la réception."
        )

    receipt_lines = list(
        PurchaseReceiptLine.objects
        .filter(receipt=receipt)
        .select_related("purchase_line", "purchase_line__article")
    )

    if not receipt_lines:
        raise ValidationError(
            "Impossible de confirmer une réception sans lignes."
        )

    for receipt_line in receipt_lines:
        purchase_line = receipt_line.purchase_line

        if purchase_line.purchase_id != purchase.id:
            raise ValidationError(
                "Une ligne de réception appartient à une autre facture."
            )

        if purchase_line.line_type != PurchaseLine.LineType.STOCK:
            raise ValidationError(
                "Seules les lignes d'achat pour stock peuvent être réceptionnées."
            )

        previous_quantity = (
            PurchaseReceiptLine.objects
            .filter(
                purchase_line=purchase_line,
                receipt__status=PurchaseReceipt.Status.CONFIRMED,
            )
            .aggregate(total=Sum("quantity_received"))["total"]
            or Decimal("0")
        )

        total_quantity = previous_quantity + receipt_line.quantity_received

        if total_quantity > purchase_line.quantity:
            raise ValidationError(
                f"Quantité reçue supérieure à la quantité commandée : "
                f"{purchase_line.description}."
            )

        if hasattr(receipt_line, "stock_movement"):
            raise ValidationError(
                "Une entrée de stock existe déjà pour cette ligne."
            )

    for receipt_line in receipt_lines:
        StockMovement.objects.create(
            article=receipt_line.purchase_line.article,
            movement_type=StockMovement.MovementType.IN,
            quantity=receipt_line.quantity_received,
            receipt_line=receipt_line,
            notes=f"Réception {receipt.receipt_number}",
        )

    receipt.status = PurchaseReceipt.Status.CONFIRMED
    receipt.save(update_fields=["status", "updated_at"])

    return receipt

@transaction.atomic
def validate_purchase(purchase_id):
    purchase = (
        Purchase.objects
        .select_for_update()
        .get(pk=purchase_id)
    )

    if purchase.status != Purchase.Status.DRAFT:
        raise ValidationError(
            "Seule une facture en brouillon peut être validée."
        )

    lines = list(
        PurchaseLine.objects.filter(purchase=purchase)
    )

    if not lines:
        raise ValidationError(
            "Impossible de valider une facture sans lignes."
        )

    for line in lines:
        if not line.description.strip():
            raise ValidationError(
                "Chaque ligne doit avoir une désignation."
            )

        if line.amount is None:
            raise ValidationError(
                f"Montant manquant : {line.description}."
            )

        if line.line_type == PurchaseLine.LineType.STOCK:
            if line.article_id is None:
                raise ValidationError(
                    f"Article manquant : {line.description}."
                )

            if line.quantity is None or line.unit_price is None:
                raise ValidationError(
                    f"Quantité ou prix unitaire manquant : {line.description}."
                )

        elif line.line_type == PurchaseLine.LineType.DIRECT:
            if not line.vehicle_id and not line.trailer_id:
                raise ValidationError(
                    f"Équipement bénéficiaire manquant : {line.description}."
                )

        else:
            raise ValidationError(
                f"Type de ligne invalide : {line.description}."
            )

    purchase.status = Purchase.Status.VALIDATED
    purchase.save(update_fields=["status", "updated_at"])

    return purchase