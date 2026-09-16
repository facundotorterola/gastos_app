import json
from datetime import date

from gastos_app import notifier
from gastos_app.card_movements import parse_card_rows


ROWS = [
    ["Fecha", "Concepto", "Cuota", "Importe"],
    ["05/08/2026", "MERCADITO RI", "", "2.340,00"],
    ["11/08/2026", "NEW BALANCE", "1/6", "4.800,00"],
    ["Movimientos en dólares"],
    ["12/08/2026", "OPENAI", "", "20,00"],
]


def _write_card_snapshot(directory, name="tarjeta-2026-08-20.json", rows=None):
    payload = {
        "source": "itau_tarjeta_movimientos_actuales",
        "scraped_at": "2026-08-20T10:00:00",
        "rows": rows or ROWS,
        "movements": parse_card_rows(rows or ROWS, today=date(2026, 8, 20)),
    }
    path = directory / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_card_movements_become_transactions(tmp_path, monkeypatch):
    _write_card_snapshot(tmp_path)
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")

    transactions = notifier.load_card_transactions()
    by_description = {item.description: item for item in transactions}

    assert len(transactions) == 3
    assert by_description["MERCADITO RI"].category == "supermercado"
    assert by_description["MERCADITO RI"].amount == -2340.0
    assert by_description["MERCADITO RI"].source == "itau_tarjeta"
    assert by_description["NEW BALANCE"].category == "ropa"
    assert by_description["OPENAI"].currency == "USD"


def test_instalment_is_carried_into_the_transaction(tmp_path, monkeypatch):
    _write_card_snapshot(tmp_path)
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")

    transactions = {item.description: item for item in notifier.load_card_transactions()}
    assert transactions["NEW BALANCE"].metadata["instalment"] == {"current": 1, "total": 6}


def test_two_snapshots_of_the_same_cycle_do_not_double_count(tmp_path, monkeypatch):
    """Cada corrida baja el ciclo entero: sin dedup el gasto se duplicaria."""
    _write_card_snapshot(tmp_path, "tarjeta-2026-08-18.json")
    _write_card_snapshot(tmp_path, "tarjeta-2026-08-20.json")
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")

    transactions = notifier.load_card_transactions()
    assert len(transactions) == 3
    assert sum(1 for item in transactions if item.description == "MERCADITO RI") == 1


def test_card_spending_lands_in_the_fortnight_report(tmp_path, monkeypatch):
    _write_card_snapshot(tmp_path)
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")

    message = notifier.build_fortnight_digest(
        notifier.load_card_transactions(), fortnight=(date(2026, 8, 1), date(2026, 8, 15))
    )

    assert "Supermercado $2.340" in message
    assert "Ropa $4.800" in message
    # El consumo en dolares va en su propia seccion, no mezclado con los pesos.
    assert "💱 USD" in message


def test_no_card_snapshot_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")
    assert notifier.load_card_transactions() == []


def test_a_corrupt_card_snapshot_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "tarjeta-2026-08-19.json").write_text("{roto", encoding="utf-8")
    _write_card_snapshot(tmp_path)
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")

    assert len(notifier.load_card_transactions()) == 3


def test_card_refunds_are_treated_as_refunds(tmp_path, monkeypatch):
    rows = [
        ["Fecha", "Concepto", "Cuota", "Importe"],
        ["05/08/2026", "MERCADITO RI", "", "2.340,00"],
        ["06/08/2026", "DEVOLUCION MERCADITO RI", "", "340,00"],
    ]
    _write_card_snapshot(tmp_path, rows=rows)
    monkeypatch.setattr(notifier, "NOTIFIER_DATA_PATH", tmp_path / "data.json")

    transactions = notifier.load_card_transactions()
    refunds = [item for item in transactions if item.transfer_group == "refund"]
    assert len(refunds) == 1

    message = notifier.build_fortnight_digest(
        transactions, fortnight=(date(2026, 8, 1), date(2026, 8, 15))
    )
    # 2.340 de consumo menos 340 devueltos.
    assert "Supermercado $2.000" in message


# --- comercios que no se aprenden ------------------------------------------


def test_a_marketplace_correction_does_not_leave_a_rule(tmp_path, monkeypatch):
    """Corregir una compra de marketplace no puede decidir por las que vienen."""
    from gastos_app import classification, storage

    rules_path = tmp_path / "rules.json"
    monkeypatch.setattr(storage, "DEFAULT_RULES_PATH", rules_path)
    monkeypatch.setattr(classification, "load_category_rules", lambda: storage.load_category_rules(rules_path))
    monkeypatch.setattr(classification, "save_category_rules", lambda r: storage.save_category_rules(r, rules_path))

    classification.learn_category("MERPAGO*COMPRALOAHOR", "hogar")

    rules = storage.load_category_rules(rules_path)
    assert "merpago*compraloahor" not in rules["exact"]
    assert "merpago*compraloahor" not in rules["patterns"]


def test_a_normal_merchant_still_learns(tmp_path, monkeypatch):
    from gastos_app import classification, storage

    rules_path = tmp_path / "rules.json"
    monkeypatch.setattr(storage, "DEFAULT_RULES_PATH", rules_path)
    monkeypatch.setattr(classification, "load_category_rules", lambda: storage.load_category_rules(rules_path))
    monkeypatch.setattr(classification, "save_category_rules", lambda r: storage.save_category_rules(r, rules_path))

    classification.learn_category("COMPRA ALGUN COMERCIO", "hogar")

    assert storage.load_category_rules(rules_path)["exact"]["compra algun comercio"] == "hogar"


def test_never_learned_detection():
    from gastos_app.classification import is_never_learned

    assert is_never_learned("MERPAGO*COMPRALOAHOR")
    assert is_never_learned("compralo ahora srl")
    assert not is_never_learned("COMPRA MERCADITO RI")


def test_a_per_transaction_correction_applies_only_to_that_purchase():
    from dataclasses import replace as dc_replace

    from gastos_app.classification import apply_transaction_override
    from gastos_app.models import NormalizedTransaction

    def _tx(amount):
        return NormalizedTransaction(
            date="2026-08-19", description="MERPAGO*COMPRALOAHOR", amount=amount,
            currency="UYU", type="expense", category="otros", source="itau_tarjeta",
            raw_description="MERPAGO*COMPRALOAHOR", source_file="x", account_id="y",
            document_type="z", reference=None, confidence=0.2, needs_review=True,
        )

    corrected, other = _tx(-1410.0), _tx(-2500.0)
    rules = {"transactions": {corrected.id: "hogar"}}

    assert apply_transaction_override(corrected, rules).category == "hogar"
    assert apply_transaction_override(corrected, rules).needs_review is False
    # La otra compra del mismo comercio sigue esperando que alguien la mire.
    assert apply_transaction_override(other, rules).category == "otros"
    assert apply_transaction_override(other, rules).needs_review is True
