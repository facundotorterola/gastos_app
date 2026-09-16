from __future__ import annotations

from gastos_app.classification import is_refund
from gastos_app.models import NormalizedTransaction, RawStatement


TRANSFER_KEYWORDS = ("traspaso", "ilink")
CARD_PAYMENT_KEYWORDS = ("visa-ilink", "pago tarjeta", "tarjeta")


def normalize_statement(statement: RawStatement) -> list[NormalizedTransaction]:
    transactions: list[NormalizedTransaction] = []
    for entry in statement.entries:
        if not entry.posting_date or entry.amount is None:
            continue

        description = " ".join(entry.description.split())
        movement_type = entry.movement_type or ("income" if entry.amount > 0 else "expense")
        lowered = description.lower()

        category = "otros"
        transfer_group = None
        if is_refund(description):
            # Devolucion de IVA o reverso de compra: entra como credito pero no
            # es ingreso. La categoria la resuelve despues la clasificacion.
            transfer_group = "refund"
        elif any(token in lowered for token in TRANSFER_KEYWORDS):
            category = "transfer"
            transfer_group = "internal_transfer"
        elif any(token in lowered for token in CARD_PAYMENT_KEYWORDS):
            category = "card_payment"
            transfer_group = "credit_card_payment"
        elif movement_type == "income":
            category = "ingreso"

        transactions.append(
            NormalizedTransaction(
                date=entry.posting_date,
                description=description,
                amount=entry.amount,
                currency=entry.currency or statement.currency,
                type=movement_type,
                category=category,
                source=statement.source,
                raw_description=entry.description,
                source_file=statement.source_file,
                account_id=statement.account_id,
                document_type=statement.document_type,
                reference=entry.reference,
                confidence=1.0 if category in {"transfer", "card_payment", "ingreso"} else 0.0,
                needs_review=category == "otros",
                transfer_group=transfer_group,
                metadata={"raw_row": entry.raw_row, **entry.metadata, **statement.metadata},
            )
        )
    return transactions
