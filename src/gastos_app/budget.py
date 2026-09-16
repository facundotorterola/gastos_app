"""Gasto fijo vs decidible, cuotas comprometidas y control de presupuesto.

Las tres cosas responden a la misma pregunta, que los informes por si solos no
contestaban: de todo lo que gaste, sobre cuanto podia decidir algo.

Un informe que dice "gastaste 93.000" mezcla el alquiler, que no se puede
cambiar este mes, con el delivery, que si. Aca se separan, se calcula cuanto de
los meses que vienen ya esta comprometido en cuotas, y se avisa a mitad de
periodo cuando una categoria va mas rapido de lo presupuestado.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable, Optional

from gastos_app.classification import identified_by_number
from gastos_app.config import (
    BUDGETS_PATH,
    DEFAULT_CATEGORY_RULES,
    SAVINGS_CATEGORIES,
    DEFAULT_BUDGETS,
    FIXED_CATEGORIES,
    FIXED_KEYWORDS,
    PACE_ALERT_MIN_AMOUNT,
    PACE_ALERT_RATIO,
)
from gastos_app.models import NormalizedTransaction
from gastos_app.storage import read_json, write_json


EXCLUDED_CATEGORIES = {"transfer", "card_payment"} | SAVINGS_CATEGORIES


def is_fixed_expense(transaction: NormalizedTransaction) -> bool:
    """Gasto que este mes no se podia decidir.

    Se mira la categoria y tambien el comercio: `hogar` mezcla el debito
    automatico de UTE con una compra en la ferreteria, y solo el primero es
    inevitable. Por eso no alcanza con clasificar por categoria.
    """
    if transaction.category in FIXED_CATEGORIES:
        return True

    lowered = transaction.description.lower()
    if any(keyword in lowered for keyword in FIXED_KEYWORDS):
        return True

    # Las reglas por monto existen unicamente para pagos recurrentes de monto
    # fijo, donde el banco no dice a quien se le pago (el contador, la persona
    # que limpia). Si un movimiento se reconoce asi, es fijo por construccion.
    amounts = DEFAULT_CATEGORY_RULES.get("amounts") or {}
    if amounts and identified_by_number(lowered):
        return f"{abs(transaction.amount):.2f}" in amounts
    return False


def split_fixed_variable(
    transactions: Iterable[NormalizedTransaction],
) -> dict[str, dict[str, Any]]:
    """Totales de fijo y variable por moneda, netos de devoluciones."""
    result: dict[str, dict[str, Any]] = {}
    for transaction in transactions:
        if transaction.category in EXCLUDED_CATEGORIES:
            continue

        refunded = transaction.transfer_group == "refund"
        if not refunded and transaction.type != "expense":
            continue

        bucket = result.setdefault(
            transaction.currency,
            {
                "fixed": 0.0,
                "variable": 0.0,
                "fixed_categories": defaultdict(float),
                "variable_categories": defaultdict(float),
            },
        )
        amount = -abs(transaction.amount) if refunded else abs(transaction.amount)
        key = "fixed" if is_fixed_expense(transaction) else "variable"
        bucket[key] += amount
        bucket[key + "_categories"][transaction.category] += amount

    for bucket in result.values():
        total = bucket["fixed"] + bucket["variable"]
        bucket["total"] = total
        bucket["fixed_share"] = bucket["fixed"] / total if total else 0.0
        bucket["variable_share"] = bucket["variable"] / total if total else 0.0
        for key in ("fixed_categories", "variable_categories"):
            bucket[key] = dict(
                sorted(bucket[key].items(), key=lambda item: item[1], reverse=True)
            )
    return result


def instalment_commitments(
    transactions: Iterable[NormalizedTransaction],
) -> dict[str, dict[str, Any]]:
    """Cuotas que faltan pagar, por moneda.

    Una compra en 6 cuotas aparece de a una por mes, asi que el informe nunca
    muestra cuanto de los meses que vienen ya esta vendido. La cuota que se esta
    pagando ahora no cuenta como pendiente.
    """
    # Un mismo plan aparece en varios snapshots con la cuota avanzando (5/6 un
    # mes, 6/6 el siguiente). Se agrupa por plan y gana la cuota mas alta vista,
    # que es la que dice cuanto queda de verdad; sin esto el compromiso se
    # contaria una vez por snapshot.
    latest: dict[tuple[str, str, int], NormalizedTransaction] = {}
    for transaction in transactions:
        plan = (transaction.metadata or {}).get("instalment")
        if not isinstance(plan, dict):
            continue
        current, total = plan.get("current"), plan.get("total")
        if not isinstance(current, int) or not isinstance(total, int) or total <= 1:
            continue
        # Un importe positivo con plan de cuotas es un reverso, no algo a pagar.
        if transaction.amount >= 0:
            continue

        key = (transaction.currency, transaction.description, total)
        known = latest.get(key)
        if known is None or current > (known.metadata or {})["instalment"]["current"]:
            latest[key] = transaction

    result: dict[str, dict[str, Any]] = {}
    for (currency, description, total), transaction in latest.items():
        current = transaction.metadata["instalment"]["current"]
        remaining = max(0, total - current)
        if remaining == 0:
            continue

        bucket = result.setdefault(currency, {"total": 0.0, "plans": []})
        instalment_amount = abs(transaction.amount)
        bucket["total"] += instalment_amount * remaining
        bucket["plans"].append(
            {
                "description": description,
                "category": transaction.category,
                "instalment_amount": instalment_amount,
                "current": current,
                "total_instalments": total,
                "remaining": remaining,
                "remaining_amount": instalment_amount * remaining,
                "last_date": transaction.date,
            }
        )

    for bucket in result.values():
        bucket["plans"].sort(key=lambda item: item["remaining_amount"], reverse=True)
    return result


def current_period_range(reference: date, *, split_day: int = 16) -> tuple[date, date]:
    """Quincena EN CURSO, la que todavia se puede cambiar.

    Es al reves que `fortnight_range`, que devuelve la ya cerrada para informar.
    Para avisar hay que mirar la que esta pasando.
    """
    if reference.day < split_day:
        return date(reference.year, reference.month, 1), date(reference.year, reference.month, 15)
    next_month = (
        date(reference.year + 1, 1, 1)
        if reference.month == 12
        else date(reference.year, reference.month + 1, 1)
    )
    return date(reference.year, reference.month, split_day), next_month - timedelta(days=1)


def load_budgets(path=BUDGETS_PATH) -> dict[str, float]:
    """Presupuesto por categoria para una quincena."""
    stored = read_json(path, default=None)
    if stored is None:
        write_json(path, DEFAULT_BUDGETS)
        return dict(DEFAULT_BUDGETS)
    if not isinstance(stored, dict):
        return dict(DEFAULT_BUDGETS)
    return {
        str(category): float(amount)
        for category, amount in stored.items()
        if isinstance(amount, (int, float))
    }


def budget_status(
    transactions: Iterable[NormalizedTransaction],
    *,
    today: date,
    period: Optional[tuple[date, date]] = None,
    budgets: Optional[dict[str, float]] = None,
    currency: str = "UYU",
) -> list[dict[str, Any]]:
    """Como viene cada categoria presupuestada contra el ritmo del periodo.

    El ritmo importa mas que el total gastado: haber usado el 60% del
    presupuesto de delivery no dice nada hasta saber si se va por el dia 5 o por
    el 14. `pace` es cuanto mas rapido se gasta que el reparto parejo: 1,0 es ir
    justo, 1,4 es ir 40% adelantado.
    """
    budgets = load_budgets() if budgets is None else budgets
    if not budgets:
        return []

    start, end = period or current_period_range(today)
    span_days = (end - start).days + 1
    # El dia en curso cuenta entero: es plata que ya pudo salir.
    elapsed_days = min(max((today - start).days + 1, 1), span_days)
    elapsed_share = elapsed_days / span_days

    spent: dict[str, float] = defaultdict(float)
    for transaction in transactions:
        if transaction.currency != currency or transaction.category in EXCLUDED_CATEGORIES:
            continue
        if not (start <= date.fromisoformat(transaction.date) <= end):
            continue
        if transaction.transfer_group == "refund":
            spent[transaction.category] -= abs(transaction.amount)
        elif transaction.type == "expense":
            spent[transaction.category] += abs(transaction.amount)

    rows: list[dict[str, Any]] = []
    for category, budget in budgets.items():
        if budget <= 0:
            continue
        used = spent.get(category, 0.0)
        used_share = used / budget
        rows.append(
            {
                "category": category,
                "budget": budget,
                "spent": used,
                "used_share": used_share,
                "remaining": budget - used,
                "pace": used_share / elapsed_share if elapsed_share else 0.0,
                "elapsed_share": elapsed_share,
                "elapsed_days": elapsed_days,
                "span_days": span_days,
                "projected": used / elapsed_share if elapsed_share else 0.0,
            }
        )
    rows.sort(key=lambda item: item["pace"], reverse=True)
    return rows


def overspending_alerts(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Las categorias que van lo bastante rapido como para avisar.

    Se filtra tambien por monto: ir al doble de ritmo en una categoria de $200 no
    es una noticia, y un aviso que salta por cualquier cosa se deja de leer.
    """
    return [
        row
        for row in rows
        if row["pace"] >= PACE_ALERT_RATIO and row["spent"] >= PACE_ALERT_MIN_AMOUNT
    ]
