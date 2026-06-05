from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gastos_app.config import DEFAULT_CATEGORY_RULES, DEFAULT_RULES_PATH, ensure_data_dirs
from gastos_app.models import NormalizedTransaction, RawStatement


def _migrate_category_aliases(rules: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    migrated = json.loads(json.dumps(rules))
    migrated.setdefault("exact", {})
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
    return migrated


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
    merged.setdefault("contains", {})
    rules.setdefault("exact", {})
    rules.setdefault("contains", {})
    merged["exact"].update(rules["exact"])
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
