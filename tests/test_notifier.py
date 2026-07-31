from datetime import date
import json
import sys
from typing import Optional

import pytest

from gastos_app.models import NormalizedTransaction
from gastos_app.notifier import _load_json_transactions, build_daily_digest, load_notification_transactions, main


def _tx(
    *,
    tx_date: str,
    description: str,
    amount: float,
    tx_type: str,
    category: str,
    metadata: Optional[dict] = None,
    currency: str = "UYU",
) -> NormalizedTransaction:
    return NormalizedTransaction(
        date=tx_date,
        description=description,
        amount=amount,
        currency=currency,
        type=tx_type,
        category=category,
        source="bank_account_uyu",
        raw_description=description,
        source_file="source.json",
        account_id="bank_uyu",
        document_type="bank_statement",
        reference=None,
        confidence=1.0,
        needs_review=False,
        metadata=metadata or {},
    )


def test_build_daily_digest_uses_yesterday_when_available():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
            metadata={"raw_row": ["27/05/2026", "COMPRA MERCADITO RI", "1200", "24800"]},
        ),
        _tx(
            tx_date="2026-05-27",
            description="REDIVA MERCADITO",
            amount=25.0,
            tx_type="income",
            category="ingreso",
            metadata={"raw_row": ["27/05/2026", "REDIVA MERCADITO", "25", "24825"]},
        ),
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "🌅 Resumen de miércoles 27 de mayo" in digest
    assert "📆 DÍA ANALIZADO" in digest
    assert "No encontré movimientos" not in digest
    assert "Supermercado (UYU): $1.200,00" in digest
    assert "🏦 Saldo al cierre" in digest
    assert "• UYU: $24.825,00" in digest
    assert "• UYU: -$1.175,00" in digest


def test_build_daily_digest_falls_back_to_latest_available_day():
    transactions = [
        _tx(
            tx_date="2026-03-30",
            description="COMPRA TEMPLO TOSTA",
            amount=-890.0,
            tx_type="expense",
            category="salidas_a_comer",
            metadata={"raw_row": ["30/03/2026", "COMPRA TEMPLO TOSTA", "890", "25000"]},
        )
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "🌅 Resumen de lunes 30 de marzo" in digest
    assert "📌 No encontré movimientos para 2026-05-27" in digest
    assert "Salidas a comer (UYU): $890,00" in digest


def test_build_daily_digest_counts_rule_based_overrides_as_expenses():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description="DEB. CAMBIOSTOLD33073097",
            amount=-1800.0,
            tx_type="expense",
            category="hogar",
            metadata={"balance": 55429.29},
        ),
        _tx(
            tx_date="2026-05-27",
            description="COMPRA LA MOLIENDA",
            amount=-93.5,
            tx_type="expense",
            category="otros",
            metadata={"balance": 55335.79},
        ),
        _tx(
            tx_date="2026-05-27",
            description="TRASPASO A 1368010ILINK",
            amount=-2000.0,
            tx_type="expense",
            category="psicologo",
            metadata={"balance": 53337.49},
        ),
        _tx(
            tx_date="2026-05-27",
            description="REDIVA 19210LA MOLIENDA",
            amount=1.7,
            tx_type="income",
            category="ingreso",
            metadata={"balance": 55337.49},
        ),
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "💸 Gastos del día" in digest
    assert "• UYU: $3.893,50 en 3 movimientos" in digest
    assert "🔁 Movimientos internos y pagos" not in digest
    assert "🧠 Lectura del día" in digest
    assert "la categoría más pesada fue psicólogo con $2.000,00" in digest
    assert "el gasto más grande fue Traspaso A 1368010Ilink por $2.000,00" in digest
    assert "🔎 Detalle de salidas" in digest
    assert "Traspaso A 1368010Ilink (Psicólogo): $2.000,00" in digest
    assert "Deb. Cambiostold33073097 (Hogar): $1.800,00" in digest
    assert "• UYU: -$3.891,80" in digest


def test_build_daily_digest_includes_last_7_days_expense_summary():
    transactions = [
        _tx(
            tx_date="2026-05-21",
            description="COMPRA FROG",
            amount=-500.0,
            tx_type="expense",
            category="supermercado",
        ),
        _tx(
            tx_date="2026-05-23",
            description="COMPRA TEMPLO TOSTA",
            amount=-700.0,
            tx_type="expense",
            category="salidas_a_comer",
        ),
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
            metadata={"raw_row": ["27/05/2026", "COMPRA MERCADITO RI", "1200", "24800"]},
        ),
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "🗓️ ÚLTIMOS 7 DÍAS" in digest
    assert "📅 Período: 2026-05-21 a 2026-05-27" in digest
    assert "• UYU: $2.400,00 en 3 movimientos" in digest
    assert "🧠 Lectura de la semana" in digest
    assert "• UYU: promedio por día con gasto $800,00" in digest
    assert "• UYU: el día más cargado fue 2026-05-27 con $1.200,00" in digest
    assert "• UYU: la categoría dominante fue supermercado con $1.700,00" in digest
    assert "🧾 En qué se fue en la semana" in digest
    assert "Supermercado (UYU): $1.700,00" in digest
    assert "Salidas a comer (UYU): $700,00" in digest
    assert "• 2026-05-27 (UYU): $1.200,00 en 1 movimiento" in digest
    assert "• 2026-05-23 (UYU): $700,00 en 1 movimiento" in digest
    assert "• 2026-05-21 (UYU): $500,00 en 1 movimiento" in digest
    assert "🔎 Movimientos más pesados de la semana" in digest
    assert "• 2026-05-27: Compra Mercadito Ri (Supermercado): $1.200,00" in digest


def test_build_daily_digest_last_7_days_excludes_internal_payments():
    transactions = [
        _tx(
            tx_date="2026-05-26",
            description="DEB. VARIOS VISA-ILINK",
            amount=-4500.0,
            tx_type="expense",
            category="card_payment",
        ),
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
        ),
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "📅 Período: 2026-05-21 a 2026-05-27" in digest
    assert "• UYU: $1.200,00 en 1 movimiento" in digest
    assert "2026-05-26 (UYU): $4.500,00" not in digest


def test_build_daily_digest_prefers_source_label_over_path():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
        ),
    ]

    digest = build_daily_digest(
        transactions,
        today=date(2026, 5, 28),
        source_path=None,
        source_label="Itaú",
    )

    assert "🗂️ Fuente: Itaú" in digest


def test_load_notification_transactions_defaults_to_itau_label(tmp_path, monkeypatch):
    itau_path = tmp_path / "itau_data.json"
    itau_path.write_text(
        json.dumps(
            {
                "itaulink_msg": {
                    "data": {
                        "movimientosMesActual": {
                            "movimientos": [
                                {
                                    "id": "deb-1",
                                    "tipo": "D",
                                    "descripcion": "COMPRA      DLO*PedidosY",
                                    "codigoFormulario": "04",
                                    "descripcionAdicional": "270526 FACUNDO TORTEROLA",
                                    "fecha": {
                                        "year": 2026,
                                        "monthOfYear": 5,
                                        "dayOfMonth": 27,
                                    },
                                    "importe": 93.5,
                                    "saldo": 55335.79,
                                }
                            ]
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", itau_path)

    transactions, source_path, source_label = load_notification_transactions()

    assert len(transactions) == 1
    assert source_path == itau_path
    assert source_label == "Itaú"


def test_load_notification_transactions_prefers_latest_dated_snapshot(tmp_path, monkeypatch):
    current_data = tmp_path / "data.json"
    current_data.write_text(json.dumps({"transactions": []}), encoding="utf-8")

    may_snapshot = tmp_path / "data-2026-05-31.json"
    may_snapshot.write_text(
        json.dumps(
            {
                "transactions": [
                    {
                        "date": "2026-05-31",
                        "description": "Snapshot mayo",
                        "amount": -100.0,
                        "currency": "UYU",
                        "type": "expense",
                        "category": "otros",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    june_snapshot = tmp_path / "data-2026-06-04.json"
    june_snapshot.write_text(
        json.dumps(
            {
                "transactions": [
                    {
                        "date": "2026-06-04",
                        "description": "Snapshot junio",
                        "amount": -200.0,
                        "currency": "UYU",
                        "type": "expense",
                        "category": "otros",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", current_data)

    transactions, source_path, source_label = load_notification_transactions()

    assert len(transactions) == 1
    assert transactions[0].date == "2026-06-04"
    assert source_path == june_snapshot
    assert source_label == "Itaú"


def test_load_notification_transactions_uses_latest_snapshot_from_requested_month(tmp_path, monkeypatch):
    current_data = tmp_path / "data.json"
    current_data.write_text(json.dumps({"transactions": []}), encoding="utf-8")

    may_snapshot = tmp_path / "data-2026-05-31.json"
    may_snapshot.write_text(
        json.dumps(
            {
                "transactions": [
                    {
                        "date": "2026-05-26",
                        "description": "Compra mayo",
                        "amount": -150.0,
                        "currency": "UYU",
                        "type": "expense",
                        "category": "otros",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    june_snapshot = tmp_path / "data-2026-06-04.json"
    june_snapshot.write_text(
        json.dumps(
            {
                "transactions": [
                    {
                        "date": "2026-06-04",
                        "description": "Compra junio",
                        "amount": -250.0,
                        "currency": "UYU",
                        "type": "expense",
                        "category": "otros",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", current_data)

    transactions, source_path, source_label = load_notification_transactions(requested_date="2026-05-26")

    assert len(transactions) == 1
    assert transactions[0].date == "2026-05-26"
    assert source_path == may_snapshot
    assert source_label == "Itaú"


def test_main_exits_cleanly_when_requested_date_has_no_movements(tmp_path, monkeypatch):
    itau_path = tmp_path / "itau_data.json"
    itau_path.write_text(
        json.dumps(
            {
                "itaulink_msg": {
                    "data": {
                        "movimientosMesActual": {
                            "movimientos": [
                                {
                                    "id": "deb-1",
                                    "tipo": "D",
                                    "descripcion": "COMPRA      DLO*PedidosY",
                                    "codigoFormulario": "04",
                                    "descripcionAdicional": "270526 FACUNDO TORTEROLA",
                                    "fecha": {
                                        "year": 2026,
                                        "monthOfYear": 5,
                                        "dayOfMonth": 27,
                                    },
                                    "importe": 93.5,
                                    "saldo": 55335.79,
                                }
                            ]
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", itau_path)
    monkeypatch.setattr(sys, "argv", ["notifier", "--date", "2026-05-03"])

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == "El data seleccionado (itau_data.json) no incluye movimientos para 2026-05-03."


def test_load_notification_transactions_fails_when_requested_day_is_not_in_selected_month_snapshot(
    tmp_path,
    monkeypatch,
):
    current_data = tmp_path / "data.json"
    current_data.write_text(json.dumps({"transactions": []}), encoding="utf-8")

    may_snapshot = tmp_path / "data-2026-05-20.json"
    may_snapshot.write_text(
        json.dumps(
            {
                "transactions": [
                    {
                        "date": "2026-05-20",
                        "description": "Compra mayo",
                        "amount": -150.0,
                        "currency": "UYU",
                        "type": "expense",
                        "category": "otros",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", current_data)

    with pytest.raises(ValueError) as error:
        load_notification_transactions(requested_date="2026-05-26")

    assert str(error.value) == "El data seleccionado (data-2026-05-20.json) no incluye movimientos para 2026-05-26."


def test_load_json_transactions_supports_itau_raw_payload(tmp_path):
    payload = {
        "itaulink_msg": {
            "data": {
                "movimientosMesActual": {
                    "saldoFinal": 53337.49,
                    "movimientos": [
                        {
                            "id": "deb-1",
                            "tipo": "D",
                            "descripcion": "COMPRA      DLO*PedidosY",
                            "codigoFormulario": "04",
                            "descripcionAdicional": "270526 FACUNDO TORTEROLA",
                            "fecha": {
                                "year": 2026,
                                "monthOfYear": 5,
                                "dayOfMonth": 27,
                            },
                            "importe": 93.5,
                            "saldo": 55335.79,
                        },
                        {
                            "id": "cred-1",
                            "tipo": "C",
                            "descripcion": "REDIVA 19210LA MOLIENDA",
                            "codigoFormulario": "00",
                            "descripcionAdicional": "",
                            "fecha": {
                                "year": 2026,
                                "monthOfYear": 5,
                                "dayOfMonth": 27,
                            },
                            "importe": 1.7,
                            "saldo": 55337.49,
                        },
                        {
                            "id": "transfer-1",
                            "tipo": "D",
                            "descripcion": "TRASPASO A  1368010ILINK",
                            "codigoFormulario": "08",
                            "descripcionAdicional": "Facundo torterola - Otro",
                            "fecha": {
                                "year": 2026,
                                "monthOfYear": 5,
                                "dayOfMonth": 27,
                            },
                            "importe": 2000.0,
                            "saldo": 53337.49,
                        },
                    ]
                }
            }
        }
    }
    source = tmp_path / "itau.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    transactions = _load_json_transactions(source)

    assert len(transactions) == 3
    assert transactions[0].date == "2026-05-27"
    assert transactions[0].amount == -93.5
    assert transactions[0].category == "delivery"
    assert transactions[0].metadata["balance"] == 55335.79
    assert transactions[1].amount == 1.7
    assert transactions[1].type == "income"
    assert transactions[2].category == "psicologo"


def test_load_json_transactions_prefers_exact_rule_over_generic_change_category(tmp_path):
    payload = {
        "itaulink_msg": {
            "data": {
                "movimientosMesActual": {
                    "movimientos": [
                        {
                            "id": "deb-override-1",
                            "tipo": "D",
                            "descripcion": "DEB. CAMBIOSTOLD33073097",
                            "codigoFormulario": "05",
                            "descripcionAdicional": "",
                            "fecha": {
                                "year": 2026,
                                "monthOfYear": 5,
                                "dayOfMonth": 27,
                            },
                            "importe": 1800.0,
                            "saldo": 55429.29,
                        }
                    ]
                }
            }
        }
    }
    source = tmp_path / "itau_override.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    transactions = _load_json_transactions(source)

    assert len(transactions) == 1
    assert transactions[0].category == "hogar"
