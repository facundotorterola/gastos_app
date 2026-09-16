from datetime import date

import pytest

from gastos_app.budget import (
    budget_status,
    current_period_range,
    instalment_commitments,
    is_fixed_expense,
    overspending_alerts,
    split_fixed_variable,
)
from gastos_app.models import NormalizedTransaction


def _tx(description, amount, category, day=5, metadata=None, transfer_group=None, movement_type="expense"):
    return NormalizedTransaction(
        date=f"2026-08-{day:02d}",
        description=description,
        amount=amount,
        currency="UYU",
        type=movement_type,
        category=category,
        source="test",
        raw_description=description,
        source_file="x",
        account_id="y",
        document_type="z",
        reference=None,
        confidence=0.92,
        needs_review=False,
        transfer_group=transfer_group,
        metadata=metadata or {},
    )


# --- fijo vs decidible -----------------------------------------------------


def test_a_fixed_category_is_fixed():
    assert is_fixed_expense(_tx("COMPRA ACSAAL138570", -42109.0, "alquiler"))
    assert is_fixed_expense(_tx("COMPRA BPS608429246", -5952.0, "impuestos"))


def test_a_direct_debit_is_fixed_even_in_a_mixed_category():
    """`hogar` junta el debito de UTE con una compra en la ferreteria."""
    assert is_fixed_expense(_tx("UTE DEBITO AUTOMATIC", -2986.0, "hogar"))
    assert is_fixed_expense(_tx("ANTEL FIJO DEB.AUT.", -2138.0, "hogar"))
    assert not is_fixed_expense(_tx("COMPRA FERRETOTAL", -757.0, "hogar"))


def test_everyday_spending_is_decidable():
    assert not is_fixed_expense(_tx("COMPRA DLO*PedidosY", -400.0, "delivery"))
    assert not is_fixed_expense(_tx("COMPRA MERCADITO RI", -600.0, "supermercado"))


def test_the_split_adds_up_to_the_total():
    transactions = [
        _tx("COMPRA ACSAAL138570", -40000.0, "alquiler"),
        _tx("UTE DEBITO AUTOMATIC", -3000.0, "hogar"),
        _tx("COMPRA DLO*PedidosY", -5000.0, "delivery"),
        _tx("COMPRA MERCADITO RI", -2000.0, "supermercado"),
    ]
    split = split_fixed_variable(transactions)["UYU"]

    assert split["fixed"] == 43000.0
    assert split["variable"] == 7000.0
    assert split["total"] == 50000.0
    assert split["fixed_share"] + split["variable_share"] == pytest.approx(1.0)


def test_the_split_ignores_internal_movements():
    transactions = [
        _tx("COMPRA DLO*PedidosY", -5000.0, "delivery"),
        _tx("DEB. VARIOS VISA-ILINK", -26756.0, "card_payment"),
        _tx("TRASPASO A 111111ILINK", -1000.0, "transfer"),
    ]
    assert split_fixed_variable(transactions)["UYU"]["total"] == 5000.0


def test_the_split_nets_refunds():
    transactions = [
        _tx("COMPRA MERCADITO RI", -2000.0, "supermercado"),
        _tx("REDIVA 19210MERCADITO", 200.0, "supermercado", movement_type="income", transfer_group="refund"),
    ]
    assert split_fixed_variable(transactions)["UYU"]["variable"] == 1800.0


# --- cuotas comprometidas --------------------------------------------------


def _plan(description, amount, current, total, day=11, category="ropa"):
    return _tx(description, amount, category, day=day, metadata={"instalment": {"current": current, "total": total}})


def test_remaining_instalments_are_projected():
    plans = instalment_commitments([_plan("TIENDAMIA", -1500.0, 3, 6)])["UYU"]
    assert plans["total"] == 4500.0
    assert plans["plans"][0]["remaining"] == 3


def test_the_last_instalment_leaves_nothing_committed():
    assert instalment_commitments([_plan("FARMASHOP", -1151.6, 5, 5)]) == {}


def test_a_purchase_without_a_plan_is_not_a_commitment():
    assert instalment_commitments([_tx("COMPRA FROG", -400.0, "supermercado")]) == {}
    assert instalment_commitments([_plan("ALGO", -100.0, 1, 1)]) == {}


def test_the_same_plan_seen_twice_counts_once():
    """Cada snapshot trae el plan con la cuota avanzada; gana la mas reciente."""
    commitments = instalment_commitments([
        _plan("TIENDAMIA", -1500.0, 3, 6, day=11),
        _plan("TIENDAMIA", -1500.0, 4, 6, day=12),
    ])["UYU"]

    assert len(commitments["plans"]) == 1
    # Con la cuota 4 de 6 quedan dos, no cinco.
    assert commitments["plans"][0]["remaining"] == 2
    assert commitments["total"] == 3000.0


def test_a_reversal_is_not_a_commitment():
    assert instalment_commitments([_plan("DLO*MAPFRE", 2102.47, 8, 12)]) == {}


# --- ritmo y presupuesto ---------------------------------------------------


def test_the_current_period_is_the_one_still_open():
    assert current_period_range(date(2026, 8, 5)) == (date(2026, 8, 1), date(2026, 8, 15))
    assert current_period_range(date(2026, 8, 20)) == (date(2026, 8, 16), date(2026, 8, 31))
    assert current_period_range(date(2026, 2, 20)) == (date(2026, 2, 16), date(2026, 2, 28))


def test_pace_is_one_when_spending_matches_the_calendar():
    """Dia 8 de 15 con el 53% del presupuesto usado: va justo."""
    rows = budget_status(
        [_tx("COMPRA DLO*PedidosY", -5333.0, "delivery", day=8)],
        today=date(2026, 8, 8),
        period=(date(2026, 8, 1), date(2026, 8, 15)),
        budgets={"delivery": 10000.0},
    )
    assert rows[0]["pace"] == pytest.approx(1.0, abs=0.02)


def test_pace_over_one_means_spending_too_fast():
    rows = budget_status(
        [_tx("COMPRA DLO*PedidosY", -8000.0, "delivery", day=5)],
        today=date(2026, 8, 5),
        period=(date(2026, 8, 1), date(2026, 8, 15)),
        budgets={"delivery": 10000.0},
    )
    assert rows[0]["pace"] > 2
    # Al ritmo actual el periodo termina muy por encima del presupuesto.
    assert rows[0]["projected"] == pytest.approx(24000.0)


def test_only_fast_and_significant_categories_raise_an_alert():
    rows = budget_status(
        [
            _tx("COMPRA DLO*PedidosY", -8000.0, "delivery", day=5),
            _tx("COMPRA ALGO", -100.0, "ocio", day=5),
            _tx("COMPRA MERCADITO RI", -500.0, "supermercado", day=5),
        ],
        today=date(2026, 8, 5),
        period=(date(2026, 8, 1), date(2026, 8, 15)),
        budgets={"delivery": 10000.0, "ocio": 200.0, "supermercado": 10000.0},
    )
    alerted = {row["category"] for row in overspending_alerts(rows)}

    assert "delivery" in alerted
    # ocio va rapidisimo pero por $100: avisar seria ruido.
    assert "ocio" not in alerted
    # supermercado va tranquilo.
    assert "supermercado" not in alerted


def test_refunds_lower_the_pace():
    spent = [
        _tx("COMPRA MERCADITO RI", -6000.0, "supermercado", day=5),
        _tx("REDIVA 19210MERCADITO", 3000.0, "supermercado", day=5,
            movement_type="income", transfer_group="refund"),
    ]
    rows = budget_status(
        spent, today=date(2026, 8, 5),
        period=(date(2026, 8, 1), date(2026, 8, 15)),
        budgets={"supermercado": 10000.0},
    )
    assert rows[0]["spent"] == 3000.0


def test_spending_outside_the_period_is_not_counted():
    rows = budget_status(
        [_tx("COMPRA DLO*PedidosY", -9000.0, "delivery", day=20)],
        today=date(2026, 8, 5),
        period=(date(2026, 8, 1), date(2026, 8, 15)),
        budgets={"delivery": 10000.0},
    )
    assert rows[0]["spent"] == 0.0
    assert not overspending_alerts(rows)


def test_no_budgets_means_no_alerts():
    assert budget_status([], today=date(2026, 8, 5), budgets={}) == []


# --- el giro para la casa no es gasto --------------------------------------


def test_a_large_cambiosst_is_the_house_savings():
    """~40.000 por mes al Banco Hipotecario: no es consumo, es un activo."""
    from gastos_app.classification import infer_category
    from gastos_app.config import DEFAULT_CATEGORY_RULES

    rules = {"exact": {}, "contains": DEFAULT_CATEGORY_RULES["contains"]}
    category, _ = infer_category(
        "DEB. CAMBIOSST....792033", "expense", rules, amount=-39000.0, currency="UYU"
    )
    assert category == "ahorros_inversiones"


def test_a_small_cambiosst_is_still_a_transfer():
    from gastos_app.classification import infer_category
    from gastos_app.config import DEFAULT_CATEGORY_RULES

    rules = {"exact": {}, "contains": DEFAULT_CATEGORY_RULES["contains"]}
    category, _ = infer_category(
        "DEB. CAMBIOSST....849031", "expense", rules, amount=-3116.0, currency="UYU"
    )
    assert category == "transferencias_bancarias"


def test_selling_dollars_is_still_income_not_savings():
    """El sueldo entra vendiendo dolares: eso no puede volverse una inversion."""
    from gastos_app.classification import infer_category
    from gastos_app.config import DEFAULT_CATEGORY_RULES

    rules = {"exact": {}, "contains": DEFAULT_CATEGORY_RULES["contains"]}
    category, _ = infer_category(
        "CRE. CAMBIOSOP....894933", "income", rules, amount=40900.0, currency="UYU"
    )
    assert category == "cambio_de_monedas"


def test_savings_are_left_out_of_the_expense_split():
    savings = _tx("DEB. CAMBIOSST....792033", -39000.0, "ahorros_inversiones")
    groceries = _tx("COMPRA MERCADITO RI", -2000.0, "supermercado")

    split = split_fixed_variable([savings, groceries])["UYU"]
    assert split["total"] == 2000.0


def test_savings_do_not_count_against_a_budget():
    rows = budget_status(
        [_tx("DEB. CAMBIOSST....792033", -39000.0, "ahorros_inversiones", day=5)],
        today=date(2026, 8, 5),
        period=(date(2026, 8, 1), date(2026, 8, 15)),
        budgets={"ahorros_inversiones": 10000.0},
    )
    assert rows[0]["spent"] == 0.0


def test_the_report_shows_savings_on_its_own_line():
    from gastos_app.notifier import build_fortnight_digest

    message = build_fortnight_digest(
        [
            _tx("DEB. CAMBIOSST....792033", -39000.0, "ahorros_inversiones", day=5),
            _tx("COMPRA MERCADITO RI", -2000.0, "supermercado", day=6),
        ],
        fortnight=(date(2026, 8, 1), date(2026, 8, 15)),
    )
    # El total es solo consumo, pero el ahorro no desaparece del informe.
    assert "💸 $2.000" in message
    assert "🏠 Ahorro e inversión $39.000" in message
    assert "no cuenta como gasto" in message


def test_the_accountant_is_recognised_by_its_fixed_amount():
    """El banco no dice a quien se le pago y el comprobante nunca se repite:
    3.116 todos los meses es lo unico estable que queda."""
    from gastos_app.classification import infer_category
    from gastos_app.storage import load_category_rules

    rules = load_category_rules()
    for description in ("DEB. CAMBIOSTOLD32848053", "DEB. CAMBIOSST....849031"):
        category, _ = infer_category(description, "expense", rules, amount=-3116.0, currency="UYU")
        assert category == "servicios_profesionales", description


def test_the_amount_rule_only_applies_to_the_currency_desk():
    """Una compra de 3.116 en el supermercado no puede volverse el contador."""
    from gastos_app.classification import infer_category
    from gastos_app.storage import load_category_rules

    category, _ = infer_category(
        "COMPRA MERCADITO RI", "expense", load_category_rules(), amount=-3116.0, currency="UYU"
    )
    assert category == "supermercado"


def test_an_amount_without_a_rule_stays_a_plain_transfer():
    """1.800 y 3.116 tienen regla (limpieza y contador); 2.470 no."""
    from gastos_app.classification import infer_category
    from gastos_app.storage import load_category_rules

    category, _ = infer_category(
        "DEB. CAMBIOSTOLD35066269", "expense", load_category_rules(), amount=-2470.0, currency="UYU"
    )
    assert category == "transferencias_bancarias"


def test_a_payment_known_only_by_its_amount_counts_as_fixed():
    """No tiene descripcion que leer, pero se repite igual todos los meses."""
    assert is_fixed_expense(_tx("DEB. CAMBIOSTOLD35066269", -1800.0, "hogar"))
    assert is_fixed_expense(_tx("DEB. CAMBIOSTOLD32848053", -3116.0, "servicios_profesionales"))
    # Un CAMBIOSTOLD de otro monto no es ninguno de los dos pagos fijos.
    assert not is_fixed_expense(_tx("DEB. CAMBIOSTOLD35066269", -2470.0, "transferencias_bancarias"))
