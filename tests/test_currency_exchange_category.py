from gastos_app.classification import infer_category


def test_currency_exchange_keyword_maps_to_category():
    rules = {
        "exact": {},
        "contains": {
            "cambio_de_monedas": ["cambiostold"],
        },
    }
    category, confidence = infer_category("DEB. CAMBIOSTOLD29491753", "expense", rules)
    assert category == "cambio_de_monedas"
    assert confidence > 0.9
