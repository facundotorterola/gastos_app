from gastos_app.classification import infer_category


def test_exact_rule_overrides_keyword_rules():
    rules = {
        "exact": {"deb. cambiostold29491753": "servicios_profesionales"},
        "contains": {"servicios": ["seguro"]},
    }
    category, confidence = infer_category("DEB. CAMBIOSTOLD29491753", "expense", rules)
    assert category == "servicios_profesionales"
    assert confidence == 0.99


def test_exact_rule_can_map_specific_cambiostold_to_mascotas():
    rules = {
        "exact": {"deb. cambiostold33623251": "mascotas"},
        "contains": {"cambio_de_monedas": ["cambiostold"]},
    }
    category, confidence = infer_category("Deb. Cambiostold33623251", "expense", rules)
    assert category == "mascotas"
    assert confidence == 0.99


def test_exact_rule_can_map_specific_cambiostold_to_servicios_profesionales():
    rules = {
        "exact": {"deb. cambiostold33774811": "servicios_profesionales"},
        "contains": {"cambio_de_monedas": ["cambiostold"]},
    }
    category, confidence = infer_category("Deb. Cambiostold33774811", "expense", rules)
    assert category == "servicios_profesionales"
    assert confidence == 0.99


def test_exact_rule_can_map_visa_ilink_to_card_payment():
    rules = {
        "exact": {"deb. varios visa-ilink": "card_payment"},
        "contains": {"transfer": ["visa-ilink"]},
    }
    category, confidence = infer_category("Deb. Varios Visa-Ilink", "expense", rules)
    assert category == "card_payment"
    assert confidence == 0.99
