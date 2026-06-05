from gastos_app.classification import infer_category


def test_additional_keyword_rules_map_expected_categories():
    rules = {
        "exact": {"hotel italiano": "viajes"},
        "contains": {
            "ocio": ["recrea", "padel"],
            "ropa": ["decathlon", "pimenton", "daniel cassin", "lolita"],
            "hogar": ["riogas", "todolandia"],
            "viajes": ["hotel", "turil", "buquebus", "buque bus"],
            "transferencias_bancarias": ["cambiosst"],
            "ahorros_inversiones": ["ahorro"],
        },
    }

    assert infer_category("MERPAGO*RECREA", "expense", rules)[0] == "ocio"
    assert infer_category("DECATHLON PTA CARRET", "expense", rules)[0] == "ropa"
    assert infer_category("PIMENTON S.R.L", "expense", rules)[0] == "ropa"
    assert infer_category("RIOGAS POCITOS", "expense", rules)[0] == "hogar"
    assert infer_category("BUQUEBUS", "expense", rules)[0] == "viajes"
    assert infer_category("HOTEL ITALIANO", "expense", rules)[0] == "viajes"
    assert infer_category("DEB. CAMBIOSST....581533", "expense", rules)[0] == "transferencias_bancarias"
