from gastos_app.classification import (
    infer_category,
    infer_category_from_candidates,
    needle_matches,
)


CAMBIOS_RULES = {
    "exact": {},
    "contains": {
        "cambio_de_monedas": ["cambiosop", "cambiostold", "cambiostolc"],
        "transferencias_bancarias": ["cambiosst", "traspaso a"],
    },
}


def test_small_currency_desk_movement_is_a_bank_transfer():
    category, _ = infer_category(
        "DEB. CAMBIOSTOLD37008144", "expense", CAMBIOS_RULES, amount=-1800.0, currency="UYU"
    )
    assert category == "transferencias_bancarias"


def test_large_currency_desk_movement_is_a_currency_exchange():
    category, _ = infer_category(
        "CRE. CAMBIOSOP....863626", "income", CAMBIOS_RULES, amount=45589.0, currency="UYU"
    )
    assert category == "cambio_de_monedas"


def test_currency_desk_threshold_is_exclusive():
    """10k justo no alcanza: recien arriba del umbral es cambio de moneda."""
    at_threshold, _ = infer_category(
        "DEB. CAMBIOSTOLD37008144", "expense", CAMBIOS_RULES, amount=-10_000.0, currency="UYU"
    )
    above, _ = infer_category(
        "DEB. CAMBIOSTOLD37008144", "expense", CAMBIOS_RULES, amount=-10_000.01, currency="UYU"
    )
    assert at_threshold == "transferencias_bancarias"
    assert above == "cambio_de_monedas"


def test_currency_desk_threshold_is_per_currency():
    category, _ = infer_category(
        "DEB. CAMBIOSTOLD37008144", "expense", CAMBIOS_RULES, amount=-500.0, currency="USD"
    )
    assert category == "cambio_de_monedas"


def test_without_amount_the_keyword_decides():
    """Las fuentes que no traen monto siguen clasificando como antes."""
    category, _ = infer_category("DEB. CAMBIOSTOLD37008144", "expense", CAMBIOS_RULES)
    assert category == "cambio_de_monedas"


def test_amount_does_not_touch_categories_outside_the_currency_desk():
    rules = {"exact": {}, "contains": {"alquiler": ["acsaal"]}}
    category, _ = infer_category(
        "COMPRA ACSAAL138570", "expense", rules, amount=-42109.0, currency="UYU"
    )
    assert category == "alquiler"


def test_big_transfer_to_a_person_is_not_a_currency_exchange():
    category, _ = infer_category(
        "TRASPASO A 5030187ILINK", "expense", CAMBIOS_RULES, amount=-60_000.0, currency="UYU"
    )
    assert category == "transferencias_bancarias"


def test_exact_rule_survives_the_amount_arbitration():
    rules = {
        "exact": {"deb. cambiostold33623251": "mascotas"},
        "contains": {"cambio_de_monedas": ["cambiostold"]},
    }
    category, confidence = infer_category(
        "DEB. CAMBIOSTOLD33623251", "expense", rules, amount=-1500.0, currency="UYU"
    )
    assert category == "mascotas"
    assert confidence == 0.99


def test_keyword_does_not_match_inside_a_word():
    """`spa` clasificaba todos los `traSPAso` como belleza."""
    assert not needle_matches("spa", "traspaso a 8545113ilink otro")
    assert needle_matches("spa", "compra spa mvd")


def test_keyword_still_matches_the_ids_que_itau_pega_a_la_descripcion():
    assert needle_matches("cambiostold", "deb. cambiostold37008144")
    assert needle_matches("frog", "rediva 19210frog")
    assert needle_matches("acsaal", "compra acsaal138570")
    assert needle_matches("pedidosy", "compra dlo*pedidosy")


def test_transfer_is_classified_by_counterparty_account():
    rules = {
        "exact": {},
        "accounts": {"a:8545113": "mascotas"},
        "contains": {"transferencias_bancarias": ["traspaso a"]},
    }
    category, confidence = infer_category("TRASPASO A  8545113ILINK", "expense", rules)
    assert category == "mascotas"
    assert confidence == 0.97


def test_account_rule_can_be_bound_to_the_direction_of_the_transfer():
    rules = {
        "exact": {},
        "accounts": {"de:2993577": "ingreso"},
        "contains": {"transferencias_bancarias": ["traspaso a"]},
    }
    assert infer_category("TRASPASO DE 2993577ILINK", "income", rules)[0] == "ingreso"
    assert infer_category("TRASPASO A  2993577ILINK", "expense", rules)[0] == "transferencias_bancarias"


def test_account_rule_without_direction_matches_both_ways():
    rules = {"exact": {}, "accounts": {"8545113": "mascotas"}, "contains": {}}
    assert infer_category("TRASPASO A  8545113ILINK", "expense", rules)[0] == "mascotas"
    assert infer_category("TRASPASO DE 8545113ILINK", "income", rules)[0] == "mascotas"


def test_exact_rule_on_the_bare_description_beats_a_keyword_on_the_enriched_one():
    """La regla exacta se escribe sobre una lectura del movimiento y el keyword
    generico sobre otra: la exacta tiene que ganar igual."""
    rules = {
        "exact": {"traspaso a 1368010ilink otro": "psicologo"},
        "contains": {"transferencias_bancarias": ["traspaso a"]},
    }
    candidates = [
        "TRASPASO A 1368010ILINK Facundo torterola - Otro",
        "TRASPASO A 1368010ILINK Otro",
        "TRASPASO A 1368010ILINK",
    ]
    category, confidence = infer_category_from_candidates(candidates, "expense", rules)
    assert category == "psicologo"
    assert confidence == 0.99
