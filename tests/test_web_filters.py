import pandas as pd

from gastos_app.web import _build_currency_summary, _filter_transactions


def test_filter_transactions_applies_category_and_month_filters():
    frame = pd.DataFrame(
        [
            {"month": "2026-01", "currency": "UYU", "source": "bank_account_uyu", "category": "comida"},
            {"month": "2026-02", "currency": "UYU", "source": "bank_account_uyu", "category": "delivery"},
            {"month": "2026-02", "currency": "USD", "source": "credit_card", "category": "viajes"},
        ]
    )

    filtered = _filter_transactions(
        frame,
        selected_months=["2026-02"],
        selected_currencies=["UYU"],
        selected_sources=["bank_account_uyu"],
        selected_categories=["delivery"],
    )

    assert len(filtered) == 1
    assert filtered.iloc[0]["category"] == "delivery"


def test_build_currency_summary_keeps_currencies_separate():
    frame = pd.DataFrame(
        [
            {"currency": "UYU", "type": "income", "amount": 1000.0, "abs_amount": 1000.0, "category": "ingreso", "needs_review": False},
            {"currency": "UYU", "type": "expense", "amount": -250.0, "abs_amount": 250.0, "category": "delivery", "needs_review": True},
            {"currency": "USD", "type": "expense", "amount": -10.0, "abs_amount": 10.0, "category": "viajes", "needs_review": False},
            {"currency": "USD", "type": "expense", "amount": -5.0, "abs_amount": 5.0, "category": "card_payment", "needs_review": True},
        ]
    )

    summary = _build_currency_summary(frame)

    uyu = summary.loc[summary["currency"] == "UYU"].iloc[0]
    usd = summary.loc[summary["currency"] == "USD"].iloc[0]

    assert uyu["income"] == 1000.0
    assert uyu["expenses"] == 250.0
    assert uyu["balance"] == 750.0
    assert uyu["review_count"] == 1

    assert usd["income"] == 0.0
    assert usd["expenses"] == 10.0
    assert usd["balance"] == -10.0
    assert usd["review_count"] == 1
