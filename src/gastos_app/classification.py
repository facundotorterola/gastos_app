from __future__ import annotations

import re
from dataclasses import replace
from typing import Dict, List, Tuple, Union

from gastos_app.config import KNOWN_CATEGORIES
from gastos_app.models import NormalizedTransaction
from gastos_app.storage import load_category_rules, save_category_rules


def canonicalize_description(description: str) -> str:
    normalized = description.lower()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def infer_category(
    description: str,
    movement_type: str,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> Tuple[str, float]:
    normalized = canonicalize_description(description)
    exact = rules.get("exact", {})
    contains = rules.get("contains", {})
    if normalized in exact:
        return exact[normalized], 0.99

    for category, needles in contains.items():
        for needle in needles:
            if needle and needle.lower() in normalized:
                return category, 0.92

    if movement_type == "income":
        return "ingreso", 0.8
    return "otros", 0.2


def categorize_transaction(
    transaction: NormalizedTransaction,
    rules: Dict[str, Dict[str, Union[List[str], str]]],
) -> NormalizedTransaction:
    category, confidence = infer_category(transaction.description, transaction.type, rules)
    needs_review = confidence < 0.75 or category == "otros"
    return replace(
        transaction,
        category=category,
        confidence=confidence,
        needs_review=needs_review,
    )


def categorize_transactions(transactions: list[NormalizedTransaction]) -> list[NormalizedTransaction]:
    rules = load_category_rules()
    return [categorize_transaction(transaction, rules) for transaction in transactions]


def learn_category(description: str, category: str) -> None:
    if category not in KNOWN_CATEGORIES:
        raise ValueError(f"Categoria no soportada: {category}")
    rules = load_category_rules()
    normalized = canonicalize_description(description)
    rules.setdefault("exact", {})
    rules["exact"][normalized] = category
    save_category_rules(rules)
