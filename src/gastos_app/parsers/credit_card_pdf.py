from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from gastos_app.models import RawEntry, RawStatement
from gastos_app.parsers.base import StatementParser


DATE_RE = re.compile(r"(?P<date>\d{2}/\d{2}(?:/\d{2,4})?)")
TX_RE = re.compile(r"^\s*(?P<day>\d{2})\s+(?P<month>\d{2})\s+(?P<year>\d{2})\s+(?P<body>.+?)\s*$")
AMOUNT_RE = re.compile(r"(?P<amount>-?\d[\d.]*,\d{2})")
SUMMARY_PREFIXES = (
    "saldo del estado de cuenta anterior",
    "saldo contado",
    "codigos de barra",
    "formas de pago",
    "financiacion",
    "fecha de emisi",
    "vencimiento",
    "proximo vencimiento",
    "credito disponible",
    "limite de credito",
    "financiá",
    "financia",
    "pago contado",
    "hoja",
)


def _require_pdfium():
    try:
        import pypdfium2 as pdfium
    except ModuleNotFoundError as exc:
        raise RuntimeError("Falta instalar pypdfium2 para leer PDFs.") from exc
    return pdfium


def _require_rapidocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ModuleNotFoundError as exc:
        raise RuntimeError("Falta instalar rapidocr-onnxruntime para OCR del PDF.") from exc
    return RapidOCR


def _parse_amount(text: str) -> float:
    cleaned = text.replace("$", "").replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(",") == 1 and cleaned.count(".") == 0:
        cleaned = cleaned.replace(",", ".")
    return float(cleaned)


class CreditCardPdfParser(StatementParser):
    source = "credit_card"
    document_type = "credit_card_statement"
    default_currency = "UYU"

    def parse(self, file_path: Path) -> RawStatement:
        pdfium = _require_pdfium()
        lines, metadata = self._extract_lines(file_path, pdfium)
        entries = self._parse_lines(lines)
        return RawStatement(
            source=self.source,
            account_id=metadata.get("account_id", file_path.stem),
            currency=self.default_currency,
            document_type=self.document_type,
            source_file=str(file_path),
            entries=entries,
            metadata={"line_count": len(lines), **metadata},
        )

    def _extract_lines(self, file_path: Path, pdfium) -> Tuple[List[str], dict]:
        document = pdfium.PdfDocument(str(file_path))
        aggregated_lines: list[str] = []
        direct_text_lines: list[str] = []

        for page_index in range(len(document)):
            page = document[page_index]
            text_page = page.get_textpage()
            text = text_page.get_text_range() or ""
            direct_text_lines.extend(line.strip() for line in text.splitlines() if line.strip())
            text_page.close()
            page.close()

        useful_direct_lines = [line for line in direct_text_lines if line.strip()]
        metadata = {
            "account_id": self._extract_account_id(useful_direct_lines),
            "extraction_mode": "direct_text",
        }
        if len(useful_direct_lines) >= 5:
            document.close()
            return useful_direct_lines, metadata

        RapidOCR = _require_rapidocr()
        engine = RapidOCR()
        for page_index in range(len(document)):
            page = document[page_index]
            bitmap = page.render(scale=2)
            image = bitmap.to_pil()
            ocr_result, _ = engine(image)
            if ocr_result:
                aggregated_lines.extend(item[1] for item in ocr_result if item and len(item) > 1 and item[1].strip())
            page.close()
        document.close()
        metadata["extraction_mode"] = "ocr"
        metadata["account_id"] = self._extract_account_id(aggregated_lines) or metadata["account_id"]
        return [line.strip() for line in aggregated_lines if line.strip()], metadata

    def _parse_lines(self, lines: list[str]) -> list[RawEntry]:
        entries: list[RawEntry] = []
        for line_number, line in enumerate(lines, start=1):
            match = TX_RE.match(line)
            if not match:
                continue
            body = match.group("body").strip()
            lowered = body.lower()
            if any(lowered.startswith(prefix) for prefix in SUMMARY_PREFIXES):
                continue
            if " pagos " in f" {lowered} " or lowered.startswith("pagos "):
                continue

            amounts = [amount.group("amount") for amount in AMOUNT_RE.finditer(body)]
            if not amounts:
                continue

            description = body
            for amount in amounts[-2:]:
                description = re.sub(rf"\s*{re.escape(amount)}\s*$", "", description, count=1)
            description = re.sub(r"^\d{4}\s+", "", description)
            description = re.sub(r"\s+", " ", description).strip(" -")
            if not description or description.lower() == "pagos":
                continue

            iso_date = f"20{match.group('year')}-{match.group('month')}-{match.group('day')}"
            parsed_amounts = [_parse_amount(amount) for amount in amounts[-2:]]

            for currency, amount in self._expand_amounts(parsed_amounts):
                movement_type = "expense" if amount > 0 else "income"
                entries.append(
                    RawEntry(
                        posting_date=iso_date,
                        description=description,
                        amount=-abs(amount) if movement_type == "expense" else abs(amount),
                        currency=currency,
                        movement_type=movement_type,
                        reference=None,
                        balance=None,
                        raw_row=[line],
                        metadata={"line_number": line_number},
                    )
                )
        return entries

    @staticmethod
    def _expand_amounts(parsed_amounts: List[float]) -> List[Tuple[str, float]]:
        if len(parsed_amounts) == 1:
            return [("UYU", parsed_amounts[0])]
        if len(parsed_amounts) >= 2:
            first, second = parsed_amounts[-2], parsed_amounts[-1]
            if abs(first - second) < 0.01:
                return [("USD", second)]
            expanded: List[Tuple[str, float]] = []
            if abs(first) > 0:
                expanded.append(("UYU", first))
            if abs(second) > 0:
                expanded.append(("USD", second))
            return expanded
        return []

    @staticmethod
    def _extract_account_id(lines: List[str]) -> Optional[str]:
        for line in lines:
            if "379829" in line:
                match = re.search(r"(\d{6}-\d)", line)
                if match:
                    return match.group(1)
        return None
