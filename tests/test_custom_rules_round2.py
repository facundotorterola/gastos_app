from gastos_app.classification import infer_category


def test_new_keyword_rules_map_expected_categories():
    rules = {
        "exact": {"deb. cambioscomi..341640": "comisiones_bancarias"},
        "contains": {
            "delivery": ["pizza", "lokotas"],
            "ocio": ["padel"],
            "suscripciones": ["preply"],
            "salidas_a_comer": ["mc donald", "mcdonald"],
        },
    }

    assert infer_category("COMPRA PIZZA PIEDRA", "expense", rules)[0] == "delivery"
    assert infer_category("COMPRA CORDON PADEL", "expense", rules)[0] == "ocio"
    assert infer_category("COMPRA PREPLY", "expense", rules)[0] == "suscripciones"
    assert infer_category("COMPRA MC DONALD'S", "expense", rules)[0] == "salidas_a_comer"
    assert infer_category("DEB. CAMBIOSCOMI..341640", "expense", rules)[0] == "comisiones_bancarias"
