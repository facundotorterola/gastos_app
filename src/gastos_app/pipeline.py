from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Union

from gastos_app.analysis import build_report
from gastos_app.classification import categorize_transactions
from gastos_app.config import ANALYSIS_DIR, NORMALIZED_DIR, RAW_DIR, ensure_data_dirs
from gastos_app.models import NormalizedTransaction, RawStatement
from gastos_app.normalization import normalize_statement
from gastos_app.parsers import (
    BankTextParser,
    BankUsdXlsParser,
    BankUyuXlsParser,
    CreditCardPdfParser,
)
from gastos_app.storage import clear_raw_statements, save_raw_statement, save_transactions, write_json


@dataclass
class ImportInputs:
    uyu_xls: list[Path] = field(default_factory=list)
    usd_xls: list[Path] = field(default_factory=list)
    card_pdf: list[Path] = field(default_factory=list)
    bank_text: list[Path] = field(default_factory=list)


def available_parsers() -> dict[str, object]:
    return {
        "uyu_xls": BankUyuXlsParser(),
        "usd_xls": BankUsdXlsParser(),
        "card_pdf": CreditCardPdfParser(),
        "bank_text": BankTextParser(),
    }


def parse_paths(paths: Iterable[Union[Path, str]]) -> list[Path]:
    return [Path(path) for path in paths if path]


def normalize_file_name(value: str) -> str:
    return value.lower().replace("ó", "o").replace("á", "a").replace("é", "e").replace("í", "i").replace("ú", "u")


def infer_statement_kind(file_path: Path) -> Optional[str]:
    suffix = file_path.suffix.lower()
    name = normalize_file_name(file_path.name)
    if suffix == ".pdf":
        return "card_pdf"
    if suffix == ".txt":
        return "bank_text"
    if suffix != ".xls":
        return None
    if any(token in name for token in ("cuenta_usd", "usd", "dolar", "3753950")):
        return "usd_xls"
    if any(token in name for token in ("cuenta_uyu", "uyu", "peso", "3753969")):
        return "uyu_xls"
    return None


def discover_statement_months(base_dir: Path) -> dict[str, dict[str, list[Path]]]:
    if not base_dir.exists():
        return {}

    discovered: dict[str, dict[str, list[Path]]] = {}
    for month_dir in sorted(path for path in base_dir.iterdir() if path.is_dir()):
        buckets = {"uyu_xls": [], "usd_xls": [], "card_pdf": [], "bank_text": []}
        for file_path in sorted(path for path in month_dir.iterdir() if path.is_file()):
            kind = infer_statement_kind(file_path)
            if kind:
                buckets[kind].append(file_path)
        if any(buckets.values()):
            discovered[month_dir.name] = buckets
    return discovered


def inputs_from_statements_dir(base_dir: Path, selected_months: Optional[list[str]] = None) -> ImportInputs:
    discovered = discover_statement_months(base_dir)
    chosen_months = selected_months or list(discovered.keys())
    inputs = ImportInputs()
    for month in chosen_months:
        month_files = discovered.get(month, {})
        for field_name in ("uyu_xls", "usd_xls", "card_pdf", "bank_text"):
            getattr(inputs, field_name).extend(month_files.get(field_name, []))
    return inputs


def _raw_output_path(field_name: str, file_path: Path, index: int) -> Path:
    stem = file_path.stem.replace(" ", "_")
    return RAW_DIR / f"{field_name}_{index:02d}_{stem}.json"


def deduplicate_transactions(transactions: list[NormalizedTransaction]) -> list[NormalizedTransaction]:
    deduped: dict[str, NormalizedTransaction] = {}
    for transaction in transactions:
        deduped.setdefault(transaction.id, transaction)
    return list(deduped.values())


def run_import(inputs: ImportInputs) -> tuple[list[NormalizedTransaction], dict]:
    ensure_data_dirs()
    clear_raw_statements(RAW_DIR)
    statements: list[RawStatement] = []
    parsers = available_parsers()
    for field_name, parser in parsers.items():
        file_paths = parse_paths(getattr(inputs, field_name))
        for index, file_path in enumerate(file_paths, start=1):
            statement = parser.parse(file_path)
            statements.append(statement)
            save_raw_statement(statement, _raw_output_path(field_name, file_path, index))

    normalized: list[NormalizedTransaction] = []
    for statement in statements:
        normalized.extend(normalize_statement(statement))

    categorized = categorize_transactions(deduplicate_transactions(normalized))
    report = build_report(categorized)
    save_transactions(categorized, NORMALIZED_DIR / "transactions.json")
    write_json(ANALYSIS_DIR / "report.json", report)
    return categorized, report
