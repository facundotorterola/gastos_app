from gastos_app.classification import infer_category


def test_psicologo_exact_rule_wins_for_specific_transfer():
    rules = {
        "exact": {"traspaso de 3083748ilink": "psicologo"},
        "contains": {"belleza": ["spa"]},
    }
    category, confidence = infer_category("TRASPASO DE 3083748ILINK", "income", rules)
    assert category == "psicologo"
    assert confidence == 0.99
