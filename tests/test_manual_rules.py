from gastos_app.classification import infer_category


def test_exact_rule_overrides_keyword_rules():
    rules = {
        "exact": {"deb. cambiostold29491753": "servicios_profesionales"},
        "contains": {"servicios": ["seguro"]},
    }
    category, confidence = infer_category("DEB. CAMBIOSTOLD29491753", "expense", rules)
    assert category == "servicios_profesionales"
    assert confidence == 0.99
