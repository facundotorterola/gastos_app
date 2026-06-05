from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from gastos_app.models import RawEntry, RawStatement
from gastos_app.parsers.base import StatementParser


DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
AMOUNT_RE = re.compile(r"^-?\$?\s?\(?[\d\.\,]+\)?$")


def _require_pandas():
    try:
        import pandas as pd
    except ModuleNotFoundError as exc:
        raise RuntimeError("Falta instalar pandas y xlrd para leer archivos .xls.") from exc
    return pd


def _clean_cell(cell: object) -> str:
    if cell is None:
        return ""
    text = str(cell).strip()
    if text == "nan":
        return ""
    return re.sub(r"\s+", " ", text)


def _parse_amount(text: str) -> Optional[float]:
    if not text:
        return None
    cleaned = text.replace("$", "").replace(" ", "")
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1]
        negative = True
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(",") == 1 and cleaned.count(".") == 0:
        cleaned = cleaned.replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


def _looks_like_amount(text: str) -> bool:
    return bool(text and AMOUNT_RE.match(text))


def _extract_account_id(rows: list[list[str]]) -> str:
    for row in rows:
        for idx, cell in enumerate(row):
            if cell.lower() == "nro de cuenta" and idx + 1 < len(row):
                candidate = row[idx + 1].strip()
                if candidate:
                    return candidate
    return "bank_uyu"


class BankUyuXlsParser(StatementParser):
    source = "bank_account_uyu"
    document_type = "bank_statement"
    default_currency = "UYU"

    def parse(self, file_path: Path) -> RawStatement:
        pd = _require_pandas()
        workbook = pd.read_excel(file_path, sheet_name=None, header=None, dtype=object, engine="xlrd")
        rows: list[list[str]] = []
        entries: list[RawEntry] = []
        account_id = "bank_uyu"

        for frame in workbook.values():
            cleaned_rows = [[_clean_cell(cell) for cell in row] for row in frame.values.tolist()]
            rows.extend(cleaned_rows)
            account_id = self._extract_account_id_from_frame(cleaned_rows) or account_id
            header_index = self._find_header_row(cleaned_rows)
            if header_index is None:
                continue

            for row in cleaned_rows[header_index + 1 :]:
                posting_date = row[1] if len(row) > 1 else ""
                concept = row[2] if len(row) > 2 else ""
                debit = _parse_amount(row[4]) if len(row) > 4 else None
                credit = _parse_amount(row[5]) if len(row) > 5 else None
                balance = _parse_amount(row[6]) if len(row) > 6 else None
                reference = row[7] if len(row) > 7 else None
                destination = row[8] if len(row) > 8 else None

                if not DATE_RE.match(posting_date) or not concept:
                    continue

                amount = None
                movement_type = "expense"
                if debit not in (None, 0):
                    amount = -abs(debit)
                    movement_type = "expense"
                elif credit not in (None, 0):
                    amount = abs(credit)
                    movement_type = "income"

                if amount is None:
                    continue

                description = concept.strip()
                if destination:
                    description = f"{description} {destination}".strip()

                entries.append(
                    RawEntry(
                        posting_date=self._normalize_date(posting_date),
                        description=self._clean_description(description),
                        amount=amount,
                        currency=self.default_currency,
                        movement_type=movement_type,
                        reference=reference or None,
                        balance=balance,
                        raw_row=[cell for cell in row if cell],
                        metadata={"destination": destination or None},
                    )
                )

        return RawStatement(
            source=self.source,
            account_id=account_id,
            currency=self.default_currency,
            document_type=self.document_type,
            source_file=str(file_path),
            entries=entries,
            metadata={"row_count": len(rows)},
        )

    @staticmethod
    def _normalize_date(value: str) -> str:
        day, month, year = value.split("/")
        return f"{year}-{month}-{day}"

    @staticmethod
    def _clean_description(value: str) -> str:
        value = re.sub(r"\s+", " ", value)
        return value.strip()

    @staticmethod
    def _find_header_row(rows: list[list[str]]) -> Optional[int]:
        for index, row in enumerate(rows):
            row_text = " ".join(cell.lower() for cell in row if cell)
            if "fecha" in row_text and "concepto" in row_text and "saldo" in row_text:
                return index
        return None

    @staticmethod
    def _extract_account_id_from_frame(rows: list[list[str]]) -> Optional[str]:
        for row in rows:
            joined = [cell for cell in row if cell]
            for index, cell in enumerate(joined):
                if cell.lower() == "nro de cuenta" and index + 1 < len(joined):
                    return joined[index + 1]
        return None
