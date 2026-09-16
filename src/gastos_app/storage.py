from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gastos_app.config import (
    DEFAULT_CATEGORY_RULES,
    DEFAULT_RULES_PATH,
    RELOCATED_KEYWORDS,
    ensure_data_dirs,
)
from gastos_app.models import NormalizedTransaction, RawStatement


def _migrate_category_aliases(rules: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    migrated = json.loads(json.dumps(rules))
    migrated.setdefault("exact", {})
    migrated.setdefault("accounts", {})
    migrated.setdefault("transactions", {})
    migrated.setdefault("amounts", {})
    migrated.setdefault("patterns", {})
    migrated.setdefault("contains", {})

    for description, category in list(migrated["exact"].items()):
        if category == "comida":
            migrated["exact"][description] = "salidas_a_comer"

    comida_keywords = list(migrated["contains"].get("comida", []))
    salidas_keywords = list(migrated["contains"].get("salidas_a_comer", []))
    for keyword in comida_keywords:
        if keyword not in salidas_keywords:
            salidas_keywords.append(keyword)
    if salidas_keywords:
        migrated["contains"]["salidas_a_comer"] = salidas_keywords
    migrated["contains"].pop("comida", None)

    for category, keywords in RELOCATED_KEYWORDS.items():
        existing = migrated["contains"].get(category)
        if not existing:
            continue
        migrated["contains"][category] = [word for word in existing if word not in keywords]

    return _derive_patterns_from_exact(migrated)


def _derive_patterns_from_exact(rules: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Convierte las reglas exactas ya aprendidas en reglas generalizadas.

    Un tercio de las reglas exactas trae adentro un numero de terminal, de
    comprobante o de cuota, asi que solo pueden volver a matchear ese mismo
    movimiento. Se derivan aca en vez de borrarse: la regla exacta se conserva
    para reprocesar extractos viejos y la generalizada cubre el mes que viene.

    Si dos reglas exactas generalizan al mismo texto con categorias distintas no
    se deriva ninguna: no hay forma de saber cual gana, y adivinar seria peor
    que dejarlo caer en `otros` y que lo corrija una persona.
    """
    # Import local: classification importa storage, y al reves seria circular.
    from gastos_app.classification import generalize_description

    derived: dict[str, set[str]] = {}
    for description, category in rules.get("exact", {}).items():
        generalized = generalize_description(description)
        if generalized is None or generalized == description:
            continue
        derived.setdefault(generalized, set()).add(category)

    patterns = rules.setdefault("patterns", {})
    for generalized, categories in derived.items():
        if len(categories) != 1 or generalized in patterns:
            continue
        patterns[generalized] = next(iter(categories))
    return rules


def write_json(path: Path, payload: Any) -> None:
    ensure_data_dirs()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_raw_statement(statement: RawStatement, path: Path) -> None:
    write_json(path, statement.to_dict())


def clear_raw_statements(directory: Path) -> None:
    if not directory.exists():
        return
    for path in directory.glob("*.json"):
        path.unlink()


def save_transactions(transactions: list[NormalizedTransaction], path: Path) -> None:
    write_json(path, [transaction.to_dict() for transaction in transactions])


def load_transactions(path: Path) -> list[NormalizedTransaction]:
    payload = read_json(path, default=[])
    return [NormalizedTransaction.from_dict(item) for item in payload]


def load_category_rules(path: Path = DEFAULT_RULES_PATH) -> dict[str, dict[str, Any]]:
    rules = read_json(path, default=None)
    if rules is None:
        write_json(path, DEFAULT_CATEGORY_RULES)
        return json.loads(json.dumps(DEFAULT_CATEGORY_RULES))
    rules = _migrate_category_aliases(rules)
    merged = json.loads(json.dumps(DEFAULT_CATEGORY_RULES))
    merged.setdefault("exact", {})
    merged.setdefault("accounts", {})
    merged.setdefault("transactions", {})
    merged.setdefault("amounts", {})
    merged.setdefault("patterns", {})
    merged.setdefault("contains", {})
    rules.setdefault("exact", {})
    rules.setdefault("accounts", {})
    rules.setdefault("transactions", {})
    rules.setdefault("amounts", {})
    rules.setdefault("patterns", {})
    rules.setdefault("contains", {})
    merged["exact"].update(rules["exact"])
    merged["accounts"].update(rules["accounts"])
    merged["transactions"].update(rules["transactions"])
    merged["amounts"].update(rules["amounts"])
    merged["patterns"].update(rules["patterns"])
    for category, values in rules["contains"].items():
        existing = list(merged["contains"].get(category, []))
        for value in values:
            if value not in existing:
                existing.append(value)
        merged["contains"][category] = existing
    if merged != rules:
        write_json(path, merged)
    return merged


def save_category_rules(rules: dict[str, dict[str, Any]], path: Path = DEFAULT_RULES_PATH) -> None:
    write_json(path, rules)
