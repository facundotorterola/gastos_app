from gastos_app.classification import infer_category


def test_infer_new_category_keywords():
    rules = {
        "exact": {},
        "contains": {
            "ropa": ["new balance"],
            "vacaciones": ["hotel"],
            "delivery": ["pedidosya"],
        },
    }

    assert infer_category("NEW BALANCE 1/2", "expense", rules)[0] == "ropa"
    assert infer_category("HOTEL ITALIANO", "expense", rules)[0] == "vacaciones"
    assert infer_category("DLO*PEDIDOSYA", "expense", rules)[0] == "delivery"
