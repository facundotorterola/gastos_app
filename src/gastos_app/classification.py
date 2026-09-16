from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache
from typing import Dict, List, Optional, Tuple, Union

from gastos_app.config import (
    CATEGORY_PRIORITY,
    CURRENCY_DESK_KEYWORDS,
    CURRENCY_DESK_RESOLUTION,
    CURRENCY_EXCHANGE_MIN_AMOUNT,
    DEFAULT_CURRENCY_EXCHANGE_MIN_AMOUNT,
    KNOWN_CATEGORIES,
    NEVER_LEARN_KEYWORDS,
    REFUND_KEYWORDS,
)
from gastos_app.models import NormalizedTransaction
from gastos_app.storage import load_category_rules, save_category_rules


# "TRASPASO A  8545113ILINK" / "TRASPASO DE 2993577ILINK": el numero es la cuenta
# de la contraparte y es mucho mas estable que la descripcion completa.
ACCOUNT_PATTERN = re.compile(r"traspaso\s+(a|de)\s+(\d{5,})")

# Las unicas dos categorias que la mesa de cambio puede producir, y entre las
# que decide el monto.
CURRENCY_DESK_CATEGORIES = {
    "cambio_de_monedas",
    "transferencias_bancarias",
    "ahorros_inversiones",
}

# Categorias que un movimiento de entrada puede tener legitimamente. El sueldo
# entra como cambio de moneda, y una transferencia recibida como transferencia.
INCOME_COMPATIBLE_CATEGORIES = {
    "ingreso",
    "devoluciones",
    "cambio_de_monedas",
    "transferencias_bancarias",
    "transfer",
    "card_payment",
}

# "FARMACIA SAN ROQUE 3/ 4": el numero de cuota cambia en cada movimiento.
INSTALMENT_PATTERN = re.compile(r"\s*\d{1,2}\s*/\s*\d{1,2}\s*$")
DIGIT_RUN_PATTERN = re.compile(r"\d+")
PUNCTUATION_EDGES = " .,-*()/#"

# Minimo de letras que tiene que quedar para creer que todavia hay un nombre de
# comercio y no solo el codigo de la operacion.
MIN_PATTERN_LETTERS = 4


def canonicalize_description(description: str) -> str:
    normalized = description.lower()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


@lru_cache(maxsize=1024)
def _needle_pattern(needle: str) -> re.Pattern[str]:
    """Compila un keyword para que solo matchee arrancando una palabra.

    El final queda libre a proposito: Itau recorta la razon social y le pega el
    numero de comprobante ("CAMBIOSTOLD37008144", "REDIVA 19210FROG"), asi que
    exigir un borde al final romperia la mitad de las reglas. El arranque si
    tiene que ser un borde: sin eso, "spa" matcheaba dentro de "traSPAso" y
    todos los traspasos salian como belleza.
    """
    return re.compile(r"(?<![^\W\d_])" + re.escape(needle))


def needle_matches(needle: str, normalized_description: str) -> bool:
    if not needle:
        return False
    return _needle_pattern(needle.lower()).search(normalized_description) is not None


def extract_counterparty_account(normalized_description: str) -> Optional[Tuple[str, str]]:
    """Devuelve `(direccion, cuenta)` de un traspaso, o `None` si no lo es."""
    match = ACCOUNT_PATTERN.search(normalized_description)
    if match is None:
        return None
    return match.group(1), match.group(2)


def _account_category(
    normalized_description: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> Optional[str]:
    parsed = extract_counterparty_account(normalized_description)
    if parsed is None:
        return None

    direction, account = parsed
    accounts = rules.get("accounts") or {}
    for key in (f"{direction}:{account}", account):
        category = accounts.get(key)
        if category:
            return str(category)
    return None


def is_refund(description: str) -> bool:
    """Devolucion de IVA o reverso de una compra: credito que no es ingreso."""
    normalized = canonicalize_description(description)
    return any(normalized.startswith(keyword) for keyword in REFUND_KEYWORDS)


def identified_by_number(normalized_description: str) -> bool:
    """Movimientos donde el numero es la identidad y no se puede generalizar.

    En la mesa de cambio el numero es el comprobante, unico por operacion, y en
    un traspaso es la cuenta de la contraparte. Sacarles los digitos juntaria en
    una sola regla operaciones que no tienen nada que ver entre si.
    """
    if any(keyword in normalized_description for keyword in CURRENCY_DESK_KEYWORDS):
        return True
    return ACCOUNT_PATTERN.search(normalized_description) is not None


def generalize_description(description: str) -> Optional[str]:
    """Descripcion sin el numero de terminal, comprobante ni cuota.

    `COMPRA 1704 (CPATU)` y `COMPRA 1252 (CPATU)` son la misma tienda en dos
    cajas distintas, y `FARMACIA SAN ROQUE 3/ 4` y `4/ 4` la misma compra en
    cuotas. Aprendiendo la descripcion completa cada una necesita su propia
    regla y al mes siguiente vuelven a caer en `otros`.

    Devuelve `None` cuando generalizar no es seguro o no queda nombre.
    """
    normalized = canonicalize_description(description)
    if not normalized or identified_by_number(normalized):
        return None

    text = INSTALMENT_PATTERN.sub("", normalized)
    text = DIGIT_RUN_PATTERN.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(PUNCTUATION_EDGES)
    if sum(character.isalpha() for character in text) < MIN_PATTERN_LETTERS:
        return None
    return text


def _amount_category(
    normalized_description: str,
    amount: Optional[float],
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> Optional[str]:
    """Categoria por monto exacto, solo en la mesa de cambio.

    Ahi el banco no dice a quien se le pago y el comprobante nunca se repite, asi
    que un pago recurrente de monto fijo (el contador, 3.116 por mes) solo se
    puede reconocer por el monto. Fuera de la mesa de cambio no se aplica: hay
    descripcion, y adivinar por monto seria peor que leerla.
    """
    amounts = rules.get("amounts") or {}
    if not amounts or amount is None or not identified_by_number(normalized_description):
        return None
    category = amounts.get(f"{abs(amount):.2f}")
    return str(category) if category else None


def _pattern_category(
    description: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> Optional[str]:
    patterns = rules.get("patterns") or {}
    if not patterns:
        return None
    generalized = generalize_description(description)
    if generalized is None:
        return None
    category = patterns.get(generalized)
    return str(category) if category else None


@lru_cache(maxsize=256)
def _category_rank(category: str) -> int:
    try:
        return CATEGORY_PRIORITY.index(category)
    except ValueError:
        return len(CATEGORY_PRIORITY)


def _best_contains_match(
    normalized_description: str,
    contains: Dict[str, List[str]],
) -> Optional[str]:
    """Categoria del keyword mas especifico que matchea.

    Recorre todo en vez de cortar en el primer acierto: con la primera vuelta
    ganaba el que estuviera mas arriba en el diccionario, asi que `ilink` le
    ganaba a `visa-ilink` y `paquete` a `iva paquete`. Gana el keyword mas
    largo, y a igual largo el de la categoria mas concreta.
    """
    best_score: Optional[Tuple[int, int]] = None
    best_category: Optional[str] = None
    for category, needles in contains.items():
        for needle in needles:
            if not needle_matches(needle, normalized_description):
                continue
            score = (len(needle.strip()), -_category_rank(category))
            if best_score is None or score > best_score:
                best_score = score
                best_category = category
    return best_category


def currency_exchange_threshold(currency: Optional[str]) -> float:
    return CURRENCY_EXCHANGE_MIN_AMOUNT.get(
        (currency or "").upper(), DEFAULT_CURRENCY_EXCHANGE_MIN_AMOUNT
    )


def _resolve_currency_desk(
    category: str,
    normalized_description: str,
    amount: Optional[float],
    currency: Optional[str],
) -> str:
    """Separa cambio de moneda de transferencia cuando el nombre no alcanza.

    Solo interviene sobre los movimientos de la mesa de cambio: el resto de las
    categorias no se toca. Sin monto (tests o fuentes que no lo traen) se
    respeta lo que dijo el keyword.
    """
    if amount is None or category not in CURRENCY_DESK_CATEGORIES:
        return category

    for keyword, (big, small) in CURRENCY_DESK_RESOLUTION.items():
        if keyword in normalized_description:
            return big if abs(amount) > currency_exchange_threshold(currency) else small
    return category


def infer_category(
    description: str,
    movement_type: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
    amount: Optional[float] = None,
    currency: Optional[str] = None,
) -> Tuple[str, float]:
    normalized = canonicalize_description(description)
    exact = rules.get("exact", {})
    contains = rules.get("contains", {})
    if normalized in exact:
        return exact[normalized], 0.99

    account_category = _account_category(normalized, rules)
    if account_category:
        return account_category, 0.97

    amount_category = _amount_category(normalized, amount, rules)
    if amount_category:
        return amount_category, 0.96

    pattern_category = _pattern_category(normalized, rules)
    if pattern_category:
        return pattern_category, 0.95

    refund = is_refund(normalized)
    matched = _best_contains_match(normalized, contains)
    if matched:
        # Una devolucion hereda la categoria del comercio que la origino, que es
        # de donde tiene que descontar. Lo unico que no puede ser es un ingreso.
        if refund and matched == "ingreso":
            return "devoluciones", 0.9
        return _resolve_currency_desk(matched, normalized, amount, currency), 0.92

    if refund:
        return "devoluciones", 0.9
    if movement_type == "income":
        return "ingreso", 0.8
    return "otros", 0.2


def lookup_precise_category(
    description: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> Optional[Tuple[str, float]]:
    """Solo las reglas que identifican el movimiento, sin keywords genericos."""
    normalized = canonicalize_description(description)
    exact = rules.get("exact", {})
    if normalized in exact:
        return exact[normalized], 0.99

    account_category = _account_category(normalized, rules)
    if account_category:
        return account_category, 0.97

    pattern_category = _pattern_category(normalized, rules)
    if pattern_category:
        return pattern_category, 0.95
    return None


def infer_category_from_candidates(
    candidates: List[str],
    movement_type: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
    amount: Optional[float] = None,
    currency: Optional[str] = None,
) -> Tuple[str, float]:
    """Clasifica probando varias lecturas del mismo movimiento.

    Va en dos pasadas y no en una sola recorrida: una regla exacta escrita sobre
    la descripcion pelada tiene que ganarle a un keyword generico que matchea
    sobre la descripcion ampliada con la contraparte. Recorriendo candidato por
    candidato, el keyword corta la busqueda antes de llegar a la regla exacta.
    """
    for candidate in candidates:
        precise = lookup_precise_category(candidate, rules)
        if precise is not None:
            return precise

    for candidate in candidates:
        category, confidence = infer_category(
            candidate, movement_type, rules, amount=amount, currency=currency
        )
        if category != "otros":
            return category, confidence

    return "otros", 0.2


def looks_misfiled(
    movement_type: str,
    category: str,
    transfer_group: Optional[str] = None,
) -> bool:
    """Un ingreso con categoria de gasto: casi siempre una regla que quedo vieja.

    Paso con un traspaso entrante de $22.550 que seguia clasificado `psicologo`
    porque la regla se habia aprendido cuando la plata iba en la otra direccion.
    Un ingreso asi infla una categoria de gasto sin que nadie lo note, asi que
    va a la cola de revision. Las devoluciones quedan afuera: esas si tienen que
    heredar la categoria del gasto, que es de donde descuentan.
    """
    if movement_type != "income" or transfer_group == "refund":
        return False
    return category not in INCOME_COMPATIBLE_CATEGORIES


def categorize_transaction(
    transaction: NormalizedTransaction,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> NormalizedTransaction:
    category, confidence = infer_category(
        transaction.description,
        transaction.type,
        rules,
        amount=transaction.amount,
        currency=transaction.currency,
    )
    override = transaction_override(transaction.id, rules)
    if override:
        return replace(transaction, category=override, confidence=0.99, needs_review=False)

    needs_review = (
        confidence < 0.75
        or category == "otros"
        or looks_misfiled(transaction.type, category, transaction.transfer_group)
    )
    return replace(
        transaction,
        category=category,
        confidence=confidence,
        needs_review=needs_review,
    )


def categorize_transactions(transactions: list[NormalizedTransaction]) -> list[NormalizedTransaction]:
    rules = load_category_rules()
    return [categorize_transaction(transaction, rules) for transaction in transactions]


def is_never_learned(description: str) -> bool:
    """Comercio cuyo nombre no predice la categoria de la proxima compra."""
    normalized = canonicalize_description(description)
    return any(keyword in normalized for keyword in NEVER_LEARN_KEYWORDS)


def learn_transaction_category(transaction_id: str, category: str) -> None:
    """Corrige una compra puntual sin dejar una regla para las que vienen."""
    if category not in KNOWN_CATEGORIES:
        raise ValueError(f"Categoria no soportada: {category}")
    rules = load_category_rules()
    rules.setdefault("transactions", {})
    rules["transactions"][transaction_id] = category
    save_category_rules(rules)


def transaction_override(
    transaction_id: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> Optional[str]:
    category = (rules.get("transactions") or {}).get(transaction_id)
    return str(category) if category else None


def apply_transaction_override(
    transaction: NormalizedTransaction,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> NormalizedTransaction:
    """Aplica la correccion guardada para esta compra, si hay alguna."""
    category = transaction_override(transaction.id, rules)
    if not category or category == transaction.category:
        return transaction
    return replace(transaction, category=category, confidence=0.99, needs_review=False)


def learn_category(description: str, category: str) -> None:
    if category not in KNOWN_CATEGORIES:
        raise ValueError(f"Categoria no soportada: {category}")
    rules = load_category_rules()
    normalized = canonicalize_description(description)

    # En un marketplace el nombre del comercio no dice que se compro, asi que
    # una regla acertaria esta vez y mentiria las demas. La correccion de esas
    # compras va por transaccion, con `learn_transaction_category`.
    if is_never_learned(normalized):
        return

    rules.setdefault("exact", {})
    rules["exact"][normalized] = category

    # Una correccion sobre un traspaso vale para la contraparte, no para ese
    # movimiento puntual: la misma cuenta vuelve todos los meses.
    parsed = extract_counterparty_account(normalized)
    if parsed is not None:
        direction, account = parsed
        rules.setdefault("accounts", {})
        rules["accounts"][f"{direction}:{account}"] = category

    # Y una correccion sobre una compra vale para las demas cajas del mismo
    # comercio y para las cuotas que faltan.
    generalized = generalize_description(normalized)
    if generalized:
        rules.setdefault("patterns", {})
        rules["patterns"][generalized] = category

    save_category_rules(rules)
