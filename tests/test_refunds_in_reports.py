from dataclasses import replace

from gastos_app.analysis import build_report
from gastos_app.models import NormalizedTransaction
from gastos_app.notifier import build_daily_digest


def _transaction(description, amount, category, movement_type, transfer_group=None):
    return NormalizedTransaction(
        date="2026-08-17",
        description=description,
        amount=amount,
        currency="UYU",
        type=movement_type,
        category=category,
        source="itau_api",
        raw_description=description,
        source_file="test.json",
        account_id="itau_account",
        document_type="itau_movimientos_mes_actual",
        reference=None,
        confidence=0.92,
        needs_review=False,
        transfer_group=transfer_group,
    )


PURCHASE = _transaction("COMPRA FROG", -1000.0, "supermercado", "expense")
REFUND = _transaction("REDIVA 19210FROG", 100.0, "supermercado", "income", "refund")
SALARY = _transaction("TRASPASO DE 2993577ILINK", 60000.0, "ingreso", "income")


def test_refund_is_subtracted_from_the_expense_it_came_from():
    report = build_report([PURCHASE, REFUND])
    assert report["expenses_by_category"]["UYU"]["supermercado"] == 900.0
    assert report["monthly_summary"]["2026-08"]["UYU"]["expense"] == 900.0


def test_refund_is_not_counted_as_income():
    report = build_report([PURCHASE, REFUND, SALARY])
    assert report["monthly_summary"]["2026-08"]["UYU"]["income"] == 60000.0


def test_daily_digest_nets_the_refund_and_says_so():
    message = build_daily_digest([PURCHASE, REFUND], requested_date="2026-08-17")
    assert "💸 Gastos $900" in message
    assert "↩️ Devoluciones $100" in message
    assert "ya descontadas" in message
    # No se puede colar en la linea de ingresos.
    assert "💚 Ingresos" not in message
    assert "• Supermercado $900" in message


def test_category_left_negative_by_refunds_keeps_its_sign():
    """Una devolucion puede llegar el mes siguiente al gasto: si el periodo
    queda negativo, el signo es la informacion."""
    message = build_daily_digest([REFUND], requested_date="2026-08-17")
    assert "• Supermercado -$100" in message


def test_real_income_still_shows_up():
    message = build_daily_digest([PURCHASE, SALARY], requested_date="2026-08-17")
    assert "💚 Ingresos $60.000" in message


def test_refund_does_not_break_the_weekly_shared_split():
    """Supermercado y delivery se dividen con la pareja: la devolucion tiene que
    bajar lo que se cobra, no sumarse."""
    week_purchase = replace(PURCHASE, date="2026-08-11")
    week_refund = replace(REFUND, date="2026-08-12")
    report = build_report([week_purchase, week_refund])
    assert report["expenses_by_category"]["UYU"]["supermercado"] == 900.0


def test_shared_digest_subtracts_the_refund_from_what_the_partner_owes():
    from gastos_app.notifier import build_weekly_shared_digest
    from datetime import date

    week = (date(2026, 8, 10), date(2026, 8, 16))
    purchase = replace(PURCHASE, date="2026-08-11")
    refund = replace(REFUND, date="2026-08-12")

    message = build_weekly_shared_digest([purchase, refund], week=week)

    assert "Total de la semana: $900,00" in message
    assert "Te toca la mitad: $450,00" in message
    assert "-$100,00" in message
