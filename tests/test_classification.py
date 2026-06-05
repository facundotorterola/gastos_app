from gastos_app.classification import canonicalize_description, infer_category


def test_infer_category_uses_contains_rule():
    rules = {
        "exact": {},
        "contains": {
            "transporte": ["uber"],
        },
    }
    category, confidence = infer_category("DLO*UBER*RIDE", "expense", rules)
    assert category == "transporte"
    assert confidence > 0.9


def test_canonicalize_description_normalizes_spaces():
    assert canonicalize_description("  MERCADO   DISCO ") == "mercado disco"
