from gastos_app.storage import _migrate_category_aliases


def test_migrate_comida_rules_into_salidas_a_comer():
    rules = {
        "exact": {
            "compra mc donald's": "comida",
            "compra frog": "supermercado",
        },
        "contains": {
            "comida": ["mc donald", "burger king"],
            "salidas_a_comer": ["restaurant"],
        },
    }

    migrated = _migrate_category_aliases(rules)

    assert migrated["exact"]["compra mc donald's"] == "salidas_a_comer"
    assert migrated["exact"]["compra frog"] == "supermercado"
    assert "comida" not in migrated["contains"]
    assert migrated["contains"]["salidas_a_comer"] == ["restaurant", "mc donald", "burger king"]
