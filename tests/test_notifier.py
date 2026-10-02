from datetime import date
import json
import sys
from typing import Optional

import pytest

from gastos_app.models import NormalizedTransaction
from gastos_app.notifier import (
    _load_json_transactions,
    _prettify_description,
    build_daily_digest,
    build_notification_messages,
    build_weekly_shared_digest,
    is_weekly_report_day,
    load_notification_transactions,
    load_range_transactions,
    main,
    previous_week_range,
    resolve_shared_split,
)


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

    assert digest.startswith("🌅 Miércoles 27 de mayo")
    assert "Sin movimientos el" not in digest
    assert "💸 Gastos $1.200 · 1 movimiento" in digest
    assert "💚 Ingresos $25" in digest
    assert "• Supermercado $1.200" in digest
    assert "📊 Neto -$1.175 · Saldo $24.825" in digest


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

    assert digest.startswith("🌅 Lunes 30 de marzo")
    assert "📌 Sin movimientos el miércoles 27 de mayo" in digest
    assert "• Salidas a comer $890" in digest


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

    assert "💸 Gastos $3.894 · 3 movimientos" in digest
    assert "🔁 Internos (no cuentan como gasto)" not in digest
    assert "🔎 Movimientos" in digest
    assert "• Traspaso A 1368010Ilink $2.000 · psicólogo" in digest
    assert "• Cambiostold $1.800 · hogar" in digest
    assert "Neto -$3.892" in digest


def test_build_daily_digest_flags_internal_movements_apart():
    transactions = [
        _tx(
            tx_date="2026-05-27",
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

    assert "💸 Gastos $1.200 · 1 movimiento" in digest
    assert "🔁 Internos (no cuentan como gasto)" in digest
    assert "• Pago de tarjeta $4.500" in digest


def test_build_daily_digest_caps_the_movement_list():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description=f"COMPRA COMERCIO {index}",
            amount=-(100.0 + index),
            tx_type="expense",
            category="otros",
        )
        for index in range(12)
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "• Comercio 11 $111 · otros" in digest
    assert "• +4 movimientos más por $406" in digest
    assert "Comercio 0" not in digest


def test_build_daily_digest_omits_the_weekly_block_outside_monday():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
        ),
    ]

    digest = build_daily_digest(transactions, today=date(2026, 5, 28))

    assert "SEMANA" not in digest


def test_build_daily_digest_adds_the_closed_previous_week_on_monday():
    transactions = [
        # Domingo anterior a la semana reportada: no debe entrar.
        _tx(
            tx_date="2026-05-24",
            description="COMPRA VIEJO",
            amount=-9999.0,
            tx_type="expense",
            category="otros",
        ),
        _tx(
            tx_date="2026-05-25",
            description="COMPRA FROG",
            amount=-500.0,
            tx_type="expense",
            category="supermercado",
        ),
        _tx(
            tx_date="2026-05-28",
            description="COMPRA TEMPLO TOSTA",
            amount=-700.0,
            tx_type="expense",
            category="salidas_a_comer",
        ),
        _tx(
            tx_date="2026-05-31",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
        ),
    ]

    digest = build_daily_digest(transactions, today=date(2026, 6, 1))

    assert "🗓️ SEMANA 25 al 31 de mayo" in digest
    assert "💸 Total $2.400 · 3 movimientos · $343/día" in digest
    assert "• Supermercado $1.700 · 71%" in digest
    assert "• Salidas a comer $700 · 29%" in digest
    assert "📅 Día más caro: domingo 31 de mayo con $1.200" in digest
    assert "• dom 31 · Mercadito Ri $1.200 · supermercado" in digest
    assert "Compra Viejo" not in digest


def test_weekly_block_excludes_internal_payments():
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

    digest = build_daily_digest(transactions, today=date(2026, 6, 1))

    assert "💸 Total $1.200 · 1 movimiento" in digest
    assert "$4.500" not in digest


def test_build_daily_digest_hides_the_habitual_source():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
        ),
    ]

    itau = build_daily_digest(transactions, today=date(2026, 5, 28), source_label="Itaú")
    otra = build_daily_digest(
        transactions, today=date(2026, 5, 28), source_label="Archivo normalizado"
    )

    assert "🗂️ Fuente" not in itau
    assert "🗂️ Fuente: Archivo normalizado" in otra


def test_previous_week_range_returns_the_closed_monday_to_sunday():
    assert previous_week_range(date(2026, 6, 1)) == (date(2026, 5, 25), date(2026, 5, 31))
    assert previous_week_range(date(2026, 6, 4)) == (date(2026, 5, 25), date(2026, 5, 31))
    assert is_weekly_report_day(date(2026, 6, 1))
    assert not is_weekly_report_day(date(2026, 6, 2))


def _shared_week() -> list[NormalizedTransaction]:
    return [
        _tx(
            tx_date="2026-05-25",
            description="COMPRA      DLO*PedidosY",
            amount=-824.34,
            tx_type="expense",
            category="delivery",
        ),
        _tx(
            tx_date="2026-05-27",
            description="COMPRA MERCADITO RI",
            amount=-1200.0,
            tx_type="expense",
            category="supermercado",
        ),
        _tx(
            tx_date="2026-05-31",
            description="COMPRA      DLO*PedidosY",
            amount=-975.66,
            tx_type="expense",
            category="delivery",
        ),
        # Fuera de las categorias compartidas.
        _tx(
            tx_date="2026-05-27",
            description="COMPRA ACSAAL138570",
            amount=-42109.0,
            tx_type="expense",
            category="alquiler",
        ),
        # Fuera de la ventana.
        _tx(
            tx_date="2026-06-01",
            description="COMPRA MERCADITO RI",
            amount=-5000.0,
            tx_type="expense",
            category="supermercado",
        ),
    ]


def test_build_weekly_shared_digest_splits_delivery_and_supermarket():
    message = build_weekly_shared_digest(_shared_week(), today=date(2026, 6, 1))

    assert message is not None
    assert message.startswith("🧾 Gastos compartidos · 25 al 31 de mayo")
    assert "🛒 Supermercado $1.200,00" in message
    assert "• mié 27 · Mercadito Ri $1.200,00" in message
    assert "🛵 Delivery $1.800,00" in message
    assert "• lun 25 · PedidosYa $824,34" in message
    assert "• dom 31 · PedidosYa $975,66" in message
    assert "Total de la semana: $3.000,00" in message
    assert "👉 Te toca la mitad: $1.500,00" in message
    # Ni el alquiler ni el super de la semana siguiente entran en la cuenta.
    assert "Alquiler" not in message
    assert "$5.000,00" not in message


def test_build_weekly_shared_digest_returns_none_without_shared_expenses():
    transactions = [
        _tx(
            tx_date="2026-05-27",
            description="COMPRA ACSAAL138570",
            amount=-42109.0,
            tx_type="expense",
            category="alquiler",
        )
    ]

    assert build_weekly_shared_digest(transactions, today=date(2026, 6, 1)) is None


def test_build_weekly_shared_digest_warns_instead_of_staying_silent(monkeypatch):
    monkeypatch.setattr(
        "gastos_app.notifier.load_range_transactions",
        lambda start, end: ([], ["Faltan datos de julio 2026."]),
    )

    today_only = [
        _tx(
            tx_date="2026-05-31",
            description="COMPRA ACSAAL138570",
            amount=-42109.0,
            tx_type="expense",
            category="alquiler",
        )
    ]

    messages = dict(build_notification_messages(today_only, today=date(2026, 6, 1)))

    # Una semana sin datos no puede leerse como una semana sin gastos: sobre ese
    # cero se decide cuanto cobrar.
    assert "Sin gastos compartidos registrados." in messages["shared"]
    assert "⚠️ Faltan datos de julio 2026." in messages["shared"]
    assert "⚠️ Faltan datos de julio 2026." in messages["daily"]


def test_build_weekly_shared_digest_honours_a_custom_split(monkeypatch):
    monkeypatch.setenv("GASTOS_SHARED_SPLIT", "40")

    message = build_weekly_shared_digest(_shared_week(), today=date(2026, 6, 1))

    assert "👉 Te toca el 40%: $1.200,00" in message


def test_resolve_shared_split_ignores_nonsense(monkeypatch):
    monkeypatch.setenv("GASTOS_SHARED_SPLIT", "no-es-un-numero")
    assert resolve_shared_split() == 0.5

    monkeypatch.setenv("GASTOS_SHARED_SPLIT", "-3")
    assert resolve_shared_split() == 0.5

    monkeypatch.setenv("GASTOS_SHARED_SPLIT", "0,25")
    assert resolve_shared_split() == 0.25


def test_build_notification_messages_only_adds_the_shared_one_on_monday(monkeypatch):
    week = _shared_week()
    monkeypatch.setattr(
        "gastos_app.notifier.load_range_transactions", lambda start, end: (week, [])
    )

    # El 1 de junio de 2026 cae lunes y ademas es dia 1, asi que tambien
    # dispara el informe quincenal: se apaga para aislar lo que mide este test.
    tuesday = build_notification_messages(week, today=date(2026, 6, 2), include_fortnight=False)
    monday = build_notification_messages(week, today=date(2026, 6, 1), include_fortnight=False)

    assert [kind for kind, _ in tuesday] == ["daily"]
    assert [kind for kind, _ in monday] == ["daily", "shared"]
    assert "Gastos compartidos" in dict(monday)["shared"]


def test_build_notification_messages_can_skip_the_shared_message(monkeypatch):
    week = _shared_week()
    monkeypatch.setattr(
        "gastos_app.notifier.load_range_transactions", lambda start, end: (week, [])
    )

    messages = build_notification_messages(
        week, today=date(2026, 6, 1), include_shared=False, include_fortnight=False
    )

    assert [kind for kind, _ in messages] == ["daily"]
    assert "SEMANA" in dict(messages)["daily"]


def test_load_range_transactions_merges_a_week_that_crosses_months(tmp_path, monkeypatch):
    def _snapshot(day: str, movements: list[dict]) -> None:
        (tmp_path / f"data-{day}.json").write_text(
            json.dumps(
                {
                    "itaulink_msg": {
                        "data": {"movimientosMesActual": {"movimientos": movements}}
                    }
                }
            ),
            encoding="utf-8",
        )

    def _movement(day: int, month: int, amount: float, description: str) -> dict:
        return {
            "tipo": "D",
            "descripcion": description,
            "importe": amount,
            "fecha": {"year": 2026, "monthOfYear": month, "dayOfMonth": day},
        }

    # El snapshot de julio es el unico que tiene los movimientos de julio: el de
    # agosto arranca de cero porque Itau solo devuelve el mes en curso.
    _snapshot("2026-07-31", [_movement(30, 7, 500.0, "COMPRA MERCADITO RI")])
    _snapshot("2026-08-04", [_movement(2, 8, 700.0, "COMPRA MERCADITO RI")])
    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", tmp_path / "data.json")

    transactions, notes = load_range_transactions(date(2026, 7, 27), date(2026, 8, 2))

    assert sorted(transaction.date for transaction in transactions) == ["2026-07-30", "2026-08-02"]
    assert notes == []


def test_load_range_transactions_warns_about_missing_months(tmp_path, monkeypatch):
    (tmp_path / "data-2026-08-04.json").write_text(
        json.dumps({"itaulink_msg": {"data": {"movimientosMesActual": {"movimientos": []}}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", tmp_path / "data.json")

    _, notes = load_range_transactions(date(2026, 7, 27), date(2026, 8, 2))

    assert notes == ["Faltan datos de julio 2026: el total de la semana puede quedar corto."]


def test_prettify_description_strips_bank_noise():
    assert _prettify_description("COMPRA      DLO*PedidosY") == "PedidosYa"
    assert _prettify_description("COMPRA MERCADITO RI") == "Mercadito Ri"
    assert _prettify_description("DEB. CAMBIOSTOLD33073097") == "Cambiostold"
    assert _prettify_description("COMPRA DLO*UBER*RIDES") == "Uber"
    # Sin nada que limpiar queda igual.
    assert _prettify_description("Traspaso A 1368010Ilink") == "Traspaso A 1368010Ilink"
    # Si limpiar lo dejaria vacio, se conserva el original.
    assert _prettify_description("COMPRA 123456") == "Compra 123456"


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


def test_load_notification_transactions_with_empty_new_month_snapshot_falls_back_to_previous_month(
    tmp_path, monkeypatch
):
    def write_snapshot(name, transactions):
        path = tmp_path / name
        path.write_text(json.dumps({"transactions": transactions}), encoding="utf-8")
        return path

    write_snapshot("data-2026-08-31.json", [])
    write_snapshot(
        "data-2026-09-30.json",
        [
            {
                "date": "2026-09-30",
                "description": "Fin de septiembre",
                "amount": -300.0,
                "currency": "UYU",
                "type": "expense",
                "category": "otros",
            }
        ],
    )
    october = write_snapshot("data-2026-10-01.json", [])
    monkeypatch.setattr("gastos_app.notifier.NOTIFIER_DATA_PATH", tmp_path / "data.json")

    transactions, source_path, _ = load_notification_transactions(october)

    assert [transaction.date for transaction in transactions] == ["2026-09-30"]
    assert source_path == october
