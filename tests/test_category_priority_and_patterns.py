from gastos_app.classification import (
    generalize_description,
    infer_category,
    is_refund,
)
from gastos_app.config import DEFAULT_CATEGORY_RULES
from gastos_app.storage import _derive_patterns_from_exact


DEFAULTS = {"exact": {}, "contains": DEFAULT_CATEGORY_RULES["contains"]}


def _category(description, movement_type="expense", rules=None):
    return infer_category(description, movement_type, rules or DEFAULTS)[0]


# --- el keyword mas especifico gana ---------------------------------------


def test_longer_keyword_wins_over_the_shorter_one_it_contains():
    rules = {
        "exact": {},
        "contains": {"transfer": ["ilink"], "card_payment": ["visa-ilink"]},
    }
    assert _category("DEB. VARIOS VISA-ILINK", rules=rules) == "card_payment"


def test_iva_paquete_goes_to_impuestos_and_not_to_servicios():
    assert _category("IVA PAQUETE MENSUAL") == "impuestos"
    assert _category("PAQUETE BANCARIO") == "servicios"


def test_priority_breaks_the_tie_between_keywords_of_the_same_length():
    """`uber` e `cre.` miden lo mismo; transporte es mas concreto que ingreso."""
    assert _category("CRE.VARIOS DLO*UBER*RI", movement_type="income") == "transporte"


# --- categorias que antes eran inalcanzables -------------------------------


def test_veterinary_spending_reaches_mascotas():
    assert _category("COMPRA VETERINARIA GAIA") == "mascotas"
    assert _category("COMPRA PUNTO VET") == "mascotas"


def test_psicologo_is_reachable_by_keyword():
    assert _category("COMPRA PSICOLOGA MARTINEZ") == "psicologo"


# --- reglas que generalizan ------------------------------------------------


def test_generalize_drops_terminal_numbers_so_branches_share_one_rule():
    assert generalize_description("COMPRA 1704 (CPATU)") == generalize_description(
        "COMPRA 1252 (CPATU)"
    )


def test_generalize_drops_the_instalment_counter():
    assert generalize_description("FARMACIA SAN ROQUE 3/ 4") == "farmacia san roque"
    assert generalize_description("FARMACIA SAN ROQUE 4/ 4") == "farmacia san roque"


def test_generalize_refuses_movements_where_the_number_is_the_identity():
    """El comprobante de la mesa de cambio y la cuenta de un traspaso no se
    pueden borrar: juntarian operaciones que no tienen nada que ver."""
    assert generalize_description("DEB. CAMBIOSTOLD37008144") is None
    assert generalize_description("TRASPASO A  8545113ILINK") is None


def test_generalize_refuses_when_no_merchant_name_survives():
    assert generalize_description("1234567890") is None
    assert generalize_description("") is None


def test_pattern_rule_classifies_another_branch_of_the_same_merchant():
    rules = {
        "exact": {},
        "patterns": {"compra (cpatu": "supermercado"},
        "contains": {},
    }
    assert _category("COMPRA 1252 (CPATU)", rules=rules) == "supermercado"
    assert infer_category("COMPRA 1252 (CPATU)", "expense", rules)[1] == 0.95


def test_exact_rule_still_beats_the_generalized_one():
    rules = {
        "exact": {"compra 1252 (cpatu)": "salidas_a_comer"},
        "patterns": {"compra (cpatu": "supermercado"},
        "contains": {},
    }
    assert _category("COMPRA 1252 (CPATU)", rules=rules) == "salidas_a_comer"


def test_patterns_are_derived_from_the_exact_rules_already_learned():
    rules = {
        "exact": {
            "farmacia san roque 3/ 4": "salud",
            "farmacia san roque 4/ 4": "salud",
        },
        "contains": {},
    }
    derived = _derive_patterns_from_exact(rules)
    assert derived["patterns"]["farmacia san roque"] == "salud"


def test_conflicting_exact_rules_do_not_produce_a_pattern():
    """Dos reglas que generalizan igual pero con categorias distintas no dejan
    derivar nada: adivinar seria peor que mandarlo a revision."""
    rules = {
        "exact": {
            "compra 1704 (cpatu)": "supermercado",
            "compra 1252 (cpatu)": "salidas_a_comer",
        },
        "contains": {},
    }
    derived = _derive_patterns_from_exact(rules)
    assert derived["patterns"] == {}


def test_deriving_patterns_never_drops_the_exact_rules():
    rules = {"exact": {"farmacia san roque 3/ 4": "salud"}, "contains": {}}
    derived = _derive_patterns_from_exact(rules)
    assert derived["exact"]["farmacia san roque 3/ 4"] == "salud"


# --- devoluciones ----------------------------------------------------------


def test_iva_refunds_and_reversals_are_detected():
    assert is_refund("REDIVA 19210FROG")
    assert is_refund("DEV.IVA 12% REST JACKSON")
    assert is_refund("DEVOLUCION  UBR* PENDING")
    assert is_refund("CRE.VARIOS   DLO*UBER*RI")
    assert not is_refund("CRE. CAMBIOSOP....863626")
    assert not is_refund("COMPRA FROG")


def test_refund_inherits_the_category_of_the_merchant_it_came_from():
    assert _category("REDIVA 19210FROG", movement_type="income") == "supermercado"


def test_unattributable_refund_is_not_counted_as_income():
    assert _category("REDIVA 19210MERPAGO*CARD", movement_type="income") == "devoluciones"


# --- ningun keyword en dos categorias --------------------------------------


def test_no_keyword_lives_in_two_categories():
    """Un keyword repetido deja una de las dos categorias sin verlo nunca."""
    seen: dict[str, str] = {}
    duplicated: list[str] = []
    for category, needles in DEFAULT_CATEGORY_RULES["contains"].items():
        for needle in needles:
            if needle in seen:
                duplicated.append(f"{needle!r}: {seen[needle]} y {category}")
            seen[needle] = category
    assert not duplicated, duplicated


def test_every_default_category_is_ranked():
    from gastos_app.config import CATEGORY_PRIORITY, KNOWN_CATEGORIES

    assert set(DEFAULT_CATEGORY_RULES["contains"]) <= set(CATEGORY_PRIORITY)
    assert set(KNOWN_CATEGORIES) == set(CATEGORY_PRIORITY)


def test_relocated_keywords_are_cleaned_from_saved_rules():
    from gastos_app.storage import _migrate_category_aliases

    saved = {"exact": {}, "contains": {"salud": ["entrenate", "vet", "punto vet", "mapfre"]}}
    migrated = _migrate_category_aliases(saved)
    # `vet` se fue a mascotas y `mapfre` a hogar; solo queda lo que no se movio.
    assert migrated["contains"]["salud"] == ["entrenate"]
