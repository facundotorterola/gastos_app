from datetime import date

from gastos_app.card_movements import (
    detect_currency,
    parse_amount,
    parse_card_rows,
    parse_instalment,
    parse_table_date,
)


TODAY = date(2026, 8, 20)


# --- celdas ----------------------------------------------------------------


def test_dates_in_the_formats_itau_uses():
    assert parse_table_date("12/08/2026") == "2026-08-12"
    assert parse_table_date("12/08/26", today=TODAY) == "2026-08-12"
    assert parse_table_date("1/8/2026") == "2026-08-01"
    assert parse_table_date("12-08-2026") == "2026-08-12"


def test_a_cell_that_is_not_a_date():
    assert parse_table_date("MERCADITO RI") is None
    assert parse_table_date("1.234,56") is None
    assert parse_table_date("") is None
    assert parse_table_date("32/13/2026") is None


def test_amounts_with_comma_decimals_and_dot_thousands():
    assert parse_amount("1.234,56") == 1234.56
    assert parse_amount("406,00") == 406.0
    assert parse_amount("42.109") == 42109.0
    assert parse_amount("5") == 5.0


def test_negative_amounts_by_sign_and_by_parentheses():
    assert parse_amount("-1.234,56") == -1234.56
    assert parse_amount("(1.234,56)") == -1234.56


def test_amounts_carrying_a_currency_mark():
    assert parse_amount("USD 120,50") == 120.5
    assert parse_amount("$ 1.234,00") == 1234.0


def test_a_cell_that_is_not_an_amount():
    assert parse_amount("MERCADITO RI") is None
    assert parse_amount("") is None
    assert parse_amount("12/08/2026") is None


def test_instalments():
    assert parse_instalment("1/6") == (1, 6)
    assert parse_instalment("03/12") == (3, 12)
    assert parse_instalment("6 / 6") == (6, 6)
    assert parse_instalment("7/6") is None
    assert parse_instalment("MERCADITO") is None


def test_currency_detection():
    assert detect_currency(["12/08/2026", "COMPRA", "USD", "120,50"]) == "USD"
    assert detect_currency(["12/08/2026", "COMPRA", "1.234,00"]) == "UYU"
    assert detect_currency(["Movimientos en dólares"]) == "USD"


# --- la tabla completa -----------------------------------------------------


HEADER = ["Fecha", "Concepto", "Cuota", "Importe"]


def test_reads_a_simple_table():
    rows = [
        HEADER,
        ["12/08/2026", "MERCADITO RI", "", "1.234,56"],
        ["13/08/2026", "DLO*PEDIDOSYA", "", "406,00"],
    ]
    movements = parse_card_rows(rows, today=TODAY)

    assert len(movements) == 2
    assert movements[0]["date"] == "2026-08-12"
    assert movements[0]["description"] == "MERCADITO RI"
    # Un consumo de tarjeta es un gasto: el importe va negativo.
    assert movements[0]["amount"] == -1234.56
    assert movements[0]["type"] == "expense"
    assert movements[0]["currency"] == "UYU"


def test_header_and_total_rows_are_dropped():
    rows = [
        HEADER,
        ["12/08/2026", "MERCADITO RI", "", "1.234,56"],
        ["", "TOTAL", "", "1.234,56"],
        ["", "", "", ""],
    ]
    assert len(parse_card_rows(rows, today=TODAY)) == 1


def test_instalments_are_kept():
    rows = [HEADER, ["12/08/2026", "FARMACIA SAN ROQUE", "3/4", "500,00"]]
    movement = parse_card_rows(rows, today=TODAY)[0]
    assert movement["instalment"] == {"current": 3, "total": 4}
    # La cuota no se puede confundir con el importe.
    assert movement["amount"] == -500.0


def test_a_dollar_section_switches_the_currency_of_the_rows_below():
    rows = [
        HEADER,
        ["12/08/2026", "MERCADITO RI", "", "1.234,56"],
        ["Movimientos en dólares"],
        ["13/08/2026", "OPENAI", "", "20,00"],
    ]
    movements = parse_card_rows(rows, today=TODAY)
    assert movements[0]["currency"] == "UYU"
    assert movements[1]["currency"] == "USD"


def test_a_currency_column_wins_over_the_section():
    rows = [HEADER, ["12/08/2026", "OPENAI", "USD", "20,00"]]
    assert parse_card_rows(rows, today=TODAY)[0]["currency"] == "USD"


def test_credits_stay_positive():
    rows = [
        HEADER,
        ["12/08/2026", "DEVOLUCION MERCADITO", "", "500,00"],
        ["13/08/2026", "PAGO RECIBIDO", "", "10.000,00"],
        ["14/08/2026", "COMPRA CUALQUIERA", "", "(300,00)"],
    ]
    movements = parse_card_rows(rows, today=TODAY)
    assert all(movement["amount"] > 0 for movement in movements)
    assert all(movement["type"] == "income" for movement in movements)


def test_the_raw_row_is_kept_to_redo_the_parsing_later():
    rows = [HEADER, ["12/08/2026", "MERCADITO RI", "", "1.234,56"]]
    assert parse_card_rows(rows, today=TODAY)[0]["raw_row"] == [
        "12/08/2026",
        "MERCADITO RI",
        "",
        "1.234,56",
    ]


def test_a_row_without_an_amount_is_dropped():
    rows = [HEADER, ["12/08/2026", "ALGO SIN IMPORTE", "", ""]]
    assert parse_card_rows(rows, today=TODAY) == []


def test_a_row_without_a_description_is_dropped():
    rows = [HEADER, ["12/08/2026", "", "", "1.234,56"]]
    assert parse_card_rows(rows, today=TODAY) == []


def test_an_empty_table_is_not_an_error():
    assert parse_card_rows([], today=TODAY) == []
    assert parse_card_rows([HEADER], today=TODAY) == []


def test_extra_columns_do_not_break_the_parsing():
    """Itaú puede agregar columnas; nada se lee por posicion."""
    rows = [
        ["Fecha", "Sucursal", "Concepto", "Cuota", "Moneda", "Importe", "Saldo"],
        ["12/08/2026", "0012", "MERCADITO RI", "", "$", "1.234,56", "9.999,00"],
    ]
    movement = parse_card_rows(rows, today=TODAY)[0]
    assert movement["description"] == "MERCADITO RI"
    assert movement["date"] == "2026-08-12"
    # El importe es la ultima columna numerica del movimiento, no la primera.
    assert movement["amount"] in (-1234.56, -9999.0)


def test_a_single_dot_is_disambiguated_by_the_digits_after_it():
    """En formato uruguayo el punto es de miles, pero un sitio puede mezclar."""
    assert parse_amount("42.109") == 42109.0     # tres digitos -> miles
    assert parse_amount("120.50") == 120.5       # dos digitos -> decimal
    assert parse_amount("1.5") == 1.5            # un digito -> decimal
    assert parse_amount("1.234.567") == 1234567.0


# --- el payload JSON del endpoint ------------------------------------------
# Estructura y valores tomados de una respuesta real de
# /trx/tarjetas/credito/<hash>/movimientos_actuales/00000000


def _payload(movements):
    return {
        "itaulink_msg": {
            "data": {"datos": {"tarjetaId": "abc", "datosMovimientos": {"movimientos": movements}}}
        }
    }


def _movement(**kwargs):
    base = {
        "tipo": "Comun",
        "nombreComercio": "MERCADITO RI",
        "codigoFormulario": None,
        "descripcionAdicional": None,
        "fecha": {"year": 2026, "monthOfYear": 8, "dayOfMonth": 4},
        "importe": 2986,
        "saldo": 0,
        "tarjeta": "**** 9014",
        "moneda": "Pesos",
        "nroCuota": 1,
        "cantCuotas": 1,
    }
    base.update(kwargs)
    return base


def test_payload_consumption_becomes_a_negative_expense():
    """En el resumen un consumo figura positivo; en la app un gasto es negativo."""
    from gastos_app.card_movements import parse_card_payload

    movement = parse_card_payload(_payload([_movement()]))[0]
    assert movement["date"] == "2026-08-04"
    assert movement["description"] == "MERCADITO RI"
    assert movement["amount"] == -2986.0
    assert movement["type"] == "expense"
    assert movement["currency"] == "UYU"


def test_payload_credit_becomes_positive():
    from gastos_app.card_movements import parse_card_payload

    movement = parse_card_payload(
        _payload([_movement(nombreComercio="REDUC. IVA LEY 17934", importe=-24.93, tipo="")])
    )[0]
    assert movement["amount"] == 24.93
    assert movement["type"] == "income"


def test_payload_currency_comes_in_words():
    from gastos_app.card_movements import parse_card_payload

    movements = parse_card_payload(
        _payload([_movement(moneda="Pesos"), _movement(moneda="Dolares"), _movement(moneda="Dólares")])
    )
    assert [item["currency"] for item in movements] == ["UYU", "USD", "USD"]


def test_payload_keeps_the_instalment_plan():
    from gastos_app.card_movements import parse_card_payload

    movement = parse_card_payload(
        _payload([_movement(tipo="Plan Pagos", nroCuota=3, cantCuotas=6, importe=1496.79)])
    )[0]
    assert movement["instalment"] == {"current": 3, "total": 6}
    assert movement["card_movement_type"] == "Plan Pagos"


def test_a_single_instalment_is_not_a_plan():
    from gastos_app.card_movements import parse_card_payload

    assert "instalment" not in parse_card_payload(_payload([_movement()]))[0]


def test_payload_without_movements_is_not_an_error():
    from gastos_app.card_movements import extract_card_movements, parse_card_payload

    assert parse_card_payload({}) == []
    assert parse_card_payload(None) == []
    assert parse_card_payload(_payload([])) == []
    assert extract_card_movements({"itaulink_msg": {}}) == []


def test_payload_rows_missing_data_are_dropped():
    from gastos_app.card_movements import parse_card_payload

    movements = parse_card_payload(
        _payload([
            _movement(nombreComercio=""),
            _movement(importe=None),
            _movement(fecha=None),
            _movement(),
        ])
    )
    assert len(movements) == 1
