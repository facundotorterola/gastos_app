"""Parser del estado de cuenta pegado como texto.

Itaú deja descargar el estado de cuenta en `.xls`, pero copiarlo y pegarlo de la
pantalla es mucho mas rapido, y para cargar meses viejos de una sola vez fue el
camino que uso. El formato es el de la tabla en pantalla:

```text
01-07-26	COMPRA MERCADITO RI	411,00		1.918,82
01-07-26	TRASPASO DE 3083748ILINK		6.022,00	6.123,08
```

`fecha`, `descripcion`, `debito`, `credito`, `saldo`, separados por tabulacion.
El debito y el credito son excluyentes: el que este vacio dice el signo.

Las lineas de `Saldo anterior` y `Saldo final` no son movimientos, pero se leen
igual: sirven para **verificar** que el pegado no perdio ni deformo ninguna fila.
Un extracto que no cierra contra su propio saldo es un extracto que no se puede
usar para calcular nada, y es mejor saberlo al importar que descubrirlo despues
en un presupuesto raro.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Optional

from gastos_app.models import RawEntry, RawStatement
from gastos_app.parsers.base import StatementParser


DATE_PATTERN = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{2,4})$")
MONTH_HEADER_PATTERN = re.compile(r"^##\s*(\d{4})-(\d{2})")

OPENING_LABEL = "saldo anterior"
CLOSING_LABEL = "saldo final"

# Tolerancia de la verificacion: el extracto viene con dos decimales, asi que
# cualquier diferencia real es mayor que esto.
BALANCE_TOLERANCE = 0.02


def parse_amount(value: str) -> Optional[float]:
    """`1.234,56` a float. Punto de miles, coma decimal."""
    text = (value or "").strip()
    if not text:
        return None
    negative = text.startswith("-")
    text = text.lstrip("-").replace(".", "").replace(",", ".")
    try:
        amount = float(text)
    except ValueError:
        return None
    return -amount if negative else amount


def parse_statement_date(value: str) -> Optional[str]:
    match = DATE_PATTERN.match((value or "").strip())
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    if year < 100:
        year += 2000
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


class BalanceMismatch(ValueError):
    """El extracto no cierra contra su propio saldo declarado."""


def verify_balances(rows: list[dict]) -> list[str]:
    """Comprueba, mes por mes, que los movimientos expliquen el saldo.

    Devuelve la lista de meses que no cierran. Es la unica forma de saber que un
    texto pegado a mano quedo completo, y es barata: el extracto ya trae los
    numeros para hacerla.
    """
    by_month: dict[str, list[dict]] = {}
    for row in rows:
        by_month.setdefault(row["month"], []).append(row)

    failures: list[str] = []
    for month, items in sorted(by_month.items()):
        opening = next((item["balance"] for item in items if item["label"] == OPENING_LABEL), None)
        closing = next((item["balance"] for item in items if item["label"] == CLOSING_LABEL), None)
        if opening is None or closing is None:
            continue

        movements = [item for item in items if item["label"] is None]
        debits = sum(item["debit"] or 0.0 for item in movements)
        credits = sum(item["credit"] or 0.0 for item in movements)
        computed = opening - debits + credits
        if abs(computed - closing) > BALANCE_TOLERANCE:
            failures.append(
                f"{month}: los movimientos dan {computed:,.2f} y el extracto declara {closing:,.2f}"
            )
    return failures


def read_rows(text: str) -> list[dict]:
    month = None
    rows: list[dict] = []
    for raw_line in text.splitlines():
        header = MONTH_HEADER_PATTERN.match(raw_line)
        if header:
            month = f"{header.group(1)}-{header.group(2)}"
            continue
        if raw_line.startswith("#") or not raw_line.strip():
            continue

        parts = raw_line.split("\t")
        if len(parts) < 5:
            continue

        iso_date = parse_statement_date(parts[0])
        description = " ".join(parts[1].split())
        label = description.lower() if description.lower() in (OPENING_LABEL, CLOSING_LABEL) else None
        if iso_date is None and label is None:
            continue

        rows.append(
            {
                "month": month or (iso_date[:7] if iso_date else ""),
                "date": iso_date,
                "description": description,
                "label": label,
                "debit": parse_amount(parts[2]),
                "credit": parse_amount(parts[3]),
                "balance": parse_amount(parts[4]),
                "raw_row": parts,
            }
        )
    return rows


class BankTextParser(StatementParser):
    """Estado de cuenta en texto tabulado."""

    source = "bank_text"

    def __init__(self, *, currency: str = "UYU", account_id: str = "itau_pesos", strict: bool = True):
        self.currency = currency
        self.account_id = account_id
        # Con `strict` un extracto que no cierra levanta en vez de importarse a
        # medias: media importacion es peor que ninguna, porque nadie la nota.
        self.strict = strict

    def parse(self, path: Path) -> RawStatement:
        rows = read_rows(Path(path).read_text(encoding="utf-8"))
        failures = verify_balances(rows)
        if failures and self.strict:
            raise BalanceMismatch(
                "El extracto no cierra contra su saldo declarado:\n  " + "\n  ".join(failures)
            )

        entries: list[RawEntry] = []
        for row in rows:
            if row["label"] is not None or row["date"] is None:
                continue
            debit, credit = row["debit"], row["credit"]
            if debit is None and credit is None:
                continue

            amount = -abs(debit) if debit else abs(credit or 0.0)
            entries.append(
                RawEntry(
                    posting_date=row["date"],
                    description=row["description"],
                    amount=amount,
                    currency=self.currency,
                    movement_type="expense" if amount < 0 else "income",
                    balance=row["balance"],
                    raw_row=row["raw_row"],
                )
            )

        return RawStatement(
            source=self.source,
            account_id=self.account_id,
            currency=self.currency,
            document_type="bank_statement_text",
            source_file=str(path),
            entries=entries,
            metadata={"balance_check": "ok" if not failures else "; ".join(failures)},
        )
