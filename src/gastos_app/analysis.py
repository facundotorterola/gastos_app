from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from gastos_app.config import SAVINGS_CATEGORIES
from gastos_app.models import NormalizedTransaction


EXCLUDED_EXPENSE_CATEGORIES = {"transfer", "card_payment"} | SAVINGS_CATEGORIES


def _month_key(transaction: NormalizedTransaction) -> str:
    return transaction.date[:7]


def build_report(transactions: list[NormalizedTransaction]) -> dict:
    monthly_summary: dict[str, dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(lambda: {"income": 0.0, "expense": 0.0, "balance": 0.0}))
    expenses_by_category: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    totals_by_source: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    recurring_candidates: dict[tuple[str, str], list[NormalizedTransaction]] = defaultdict(list)

    for transaction in transactions:
        month = _month_key(transaction)
        signless = abs(transaction.amount)
        if transaction.transfer_group == "refund":
            # Devolucion de IVA o reverso de compra: no es ingreso, es gasto que
            # volvio. Descuenta de la categoria que lo origino.
            monthly_summary[month][transaction.currency]["expense"] -= signless
            expenses_by_category[transaction.currency][transaction.category] -= signless
        elif transaction.type == "income":
            monthly_summary[month][transaction.currency]["income"] += signless
        elif transaction.category not in EXCLUDED_EXPENSE_CATEGORIES:
            monthly_summary[month][transaction.currency]["expense"] += signless
            expenses_by_category[transaction.currency][transaction.category] += signless

        monthly_summary[month][transaction.currency]["balance"] = (
            monthly_summary[month][transaction.currency]["income"] - monthly_summary[month][transaction.currency]["expense"]
        )

        totals_by_source[transaction.source][transaction.currency] += transaction.amount

        merchant_key = transaction.description.lower().strip()
        recurring_candidates[(transaction.currency, merchant_key)].append(transaction)

    top_expenses = sorted(
        [
            transaction
            for transaction in transactions
            if transaction.type == "expense" and transaction.category not in EXCLUDED_EXPENSE_CATEGORIES
        ],
        key=lambda transaction: abs(transaction.amount),
        reverse=True,
    )[:10]

    recurring_expenses = []
    for (currency, merchant), matches in recurring_candidates.items():
        expenses = [item for item in matches if item.type == "expense" and item.category not in EXCLUDED_EXPENSE_CATEGORIES]
        if len(expenses) < 2:
            continue
        recurring_expenses.append(
            {
                "merchant": merchant,
                "currency": currency,
                "count": len(expenses),
                "total_amount": round(sum(abs(item.amount) for item in expenses), 2),
                "average_amount": round(sum(abs(item.amount) for item in expenses) / len(expenses), 2),
            }
        )

    recurring_expenses.sort(key=lambda item: (item["count"], item["total_amount"]), reverse=True)

    monthly_summary_payload = {
        month: {
            currency: {metric: round(value, 2) for metric, value in values.items()}
            for currency, values in currencies.items()
        }
        for month, currencies in monthly_summary.items()
    }
    expenses_by_category_payload = {
        currency: {category: round(value, 2) for category, value in categories.items()}
        for currency, categories in expenses_by_category.items()
    }

    daily_timeline: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for transaction in transactions:
        daily_timeline[transaction.date][transaction.currency] += transaction.amount

    return {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "monthly_summary": monthly_summary_payload,
        "expenses_by_category": expenses_by_category_payload,
        "totals_by_source": {
            source: {currency: round(amount, 2) for currency, amount in currencies.items()}
            for source, currencies in totals_by_source.items()
        },
        "top_expenses": [transaction.to_dict() for transaction in top_expenses],
        "recurring_expenses": recurring_expenses[:20],
        "review_count": sum(1 for transaction in transactions if transaction.needs_review),
        "transaction_count": len(transactions),
        "daily_timeline": {
            day: {currency: round(amount, 2) for currency, amount in currencies.items()}
            for day, currencies in sorted(daily_timeline.items())
        },
    }
