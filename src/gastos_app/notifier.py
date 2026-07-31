from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional

from gastos_app.classification import infer_category
from gastos_app.config import ROOT_DIR
from gastos_app.models import NormalizedTransaction
from gastos_app.normalization import CARD_PAYMENT_KEYWORDS, TRANSFER_KEYWORDS
from gastos_app.storage import load_category_rules, load_transactions


NOTIFIER_DATA_PATH = ROOT_DIR / "src" / "notifier" / "data" / "data.json"
FALLBACK_TRANSACTIONS_PATH = ROOT_DIR / "data" / "normalized" / "transactions.json"
EXCLUDED_EXPENSE_CATEGORIES = {"transfer", "card_payment"}

WEEKDAY_NAMES = {
    0: "lunes",
    1: "martes",
    2: "miércoles",
    3: "jueves",
    4: "viernes",
    5: "sábado",
    6: "domingo",
}

MONTH_NAMES = {
    1: "enero",
    2: "febrero",
    3: "marzo",
    4: "abril",
    5: "mayo",
    6: "junio",
    7: "julio",
    8: "agosto",
    9: "septiembre",
    10: "octubre",
    11: "noviembre",
    12: "diciembre",
}

CATEGORY_LABELS = {
    "supermercado": "Supermercado",
    "salidas_a_comer": "Salidas a comer",
    "delivery": "Delivery",
    "transporte": "Transporte",
    "cambio_de_monedas": "Cambio de monedas",
    "alquiler": "Alquiler",
    "transferencias_bancarias": "Transferencias bancarias",
    "ahorros_inversiones": "Ahorros e inversiones",
    "regalos": "Regalos",
    "viajes": "Viajes",
    "vacaciones": "Vacaciones",
    "ocio": "Ocio",
    "ropa": "Ropa",
    "belleza": "Belleza",
    "servicios": "Servicios",
    "comisiones_bancarias": "Comisiones bancarias",
    "servicios_profesionales": "Servicios profesionales",
    "psicologo": "Psicólogo",
    "salud": "Salud",
    "hogar": "Hogar",
    "mascotas": "Mascotas",
    "suscripciones": "Suscripciones",
    "impuestos": "Impuestos",
    "retiro_efectivo": "Retiro de efectivo",
    "transfer": "Transferencia interna",
    "card_payment": "Pago de tarjeta",
    "otros": "Otros",
}

NORMALIZED_TRANSACTION_REQUIRED_KEYS = {
    "date",
    "description",
    "amount",
    "currency",
    "type",
    "category",
    "source",
    "raw_description",
    "source_file",
    "account_id",
    "document_type",
    "reference",
    "confidence",
    "needs_review",
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Genera una vista previa del mensaje diario de gastos.")
    parser.add_argument("--date", help="Fecha objetivo en formato YYYY-MM-DD.")
    parser.add_argument("--source", type=Path, help="JSON fuente opcional para los movimientos.")
    parser.add_argument(
        "--today",
        help="Fecha actual en formato YYYY-MM-DD para pruebas o simulaciones.",
    )
    return parser.parse_args()


def _parse_iso_date(value: str) -> date:
    return date.fromisoformat(value)


def _format_day(value: date) -> str:
    return f"{WEEKDAY_NAMES[value.weekday()]} {value.day} de {MONTH_NAMES[value.month]}"


def _format_money(amount: float, currency: str) -> str:
    symbol = "US$" if currency == "USD" else "$" if currency == "UYU" else f"{currency} "
    rendered = f"{abs(amount):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{symbol}{rendered}"


def _format_signed_money(amount: float, currency: str) -> str:
    sign = "+" if amount > 0 else "-" if amount < 0 else ""
    return f"{sign}{_format_money(amount, currency)}"


def _humanize_category(category: str) -> str:
    return CATEGORY_LABELS.get(category, category.replace("_", " ").capitalize())


def _prettify_description(description: str) -> str:
    collapsed = " ".join(description.split())
    if collapsed.isupper():
        return collapsed.title()
    return collapsed


def _is_reportable_expense(transaction: NormalizedTransaction) -> bool:
    return transaction.type == "expense" and transaction.category not in EXCLUDED_EXPENSE_CATEGORIES


def _format_movement_count(count: int) -> str:
    return f"{count} movimiento{'s' if count != 1 else ''}"


def _append_section_header(lines: list[str], title: str) -> None:
    lines.append("")
    lines.append(title)


def _coerce_float(value: object) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().replace("$", "").replace(" ", "")
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(",") == 1 and text.count(".") == 0:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _extract_payload_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []

    direct_transactions = payload.get("transactions")
    if isinstance(direct_transactions, list):
        return [item for item in direct_transactions if isinstance(item, dict)]

    movements = (
        payload.get("itaulink_msg", {})
        .get("data", {})
        .get("movimientosMesActual", {})
        .get("movimientos")
    )
    if isinstance(movements, list):
        return [item for item in movements if isinstance(item, dict)]

    return []


def _coerce_date_text(value: Any) -> Optional[str]:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None

    year = value.get("year")
    month = value.get("monthOfYear")
    day = value.get("dayOfMonth")
    if not all(isinstance(part, int) for part in (year, month, day)):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def _build_classification_candidates(description: str, additional_description: Optional[str]) -> list[str]:
    candidates: list[str] = []
    cleaned_description = " ".join(str(description).split())
    cleaned_additional = " ".join(str(additional_description or "").split())

    if cleaned_additional:
        if "-" in cleaned_additional:
            trailing_fragment = cleaned_additional.rsplit("-", 1)[-1].strip()
            if trailing_fragment:
                candidates.append(f"{cleaned_description} {trailing_fragment}")
        candidates.append(f"{cleaned_description} {cleaned_additional}")

    candidates.append(cleaned_description)

    unique_candidates: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in unique_candidates:
            unique_candidates.append(candidate)
    return unique_candidates


def _extract_balance(transaction: NormalizedTransaction) -> Optional[float]:
    balance = _coerce_float(transaction.metadata.get("balance"))
    if balance is not None:
        return balance

    raw_row = transaction.metadata.get("raw_row")
    if not isinstance(raw_row, list):
        return None

    numeric_values = [_coerce_float(cell) for cell in raw_row[2:]]
    numeric_values = [value for value in numeric_values if value is not None]
    if not numeric_values:
        return None
    return numeric_values[-1]


def _build_transaction_from_payload(
    item: dict,
    source_path: Path,
    rules: dict[str, dict[str, Any]],
) -> Optional[NormalizedTransaction]:
    tx_date = _coerce_date_text(item.get("date") or item.get("posting_date") or item.get("fecha"))
    description = item.get("description") or item.get("raw_description") or item.get("concept") or item.get("descripcion")
    additional_description = item.get("descripcionAdicional")
    amount = _coerce_float(item.get("amount"))
    if amount is None:
        amount = _coerce_float(item.get("importe"))
    if not tx_date or not description or amount is None:
        return None

    raw_type = item.get("type") or item.get("movement_type") or item.get("tipo")
    if raw_type == "D":
        movement_type = "expense"
        amount = -abs(amount)
    elif raw_type == "C":
        movement_type = "income"
        amount = abs(amount)
    else:
        movement_type = "income" if amount > 0 else "expense"
    category = item.get("category")
    confidence = item.get("confidence")
    transfer_group = item.get("transfer_group")
    classification_candidates = _build_classification_candidates(str(description), additional_description)
    lowered = " ".join(classification_candidates[0].lower().split())
    if not category:
        category = "otros"
        confidence = 0.2
        for candidate in classification_candidates:
            inferred_category, inferred_confidence = infer_category(candidate, movement_type, rules)
            if inferred_category != "otros":
                category = inferred_category
                confidence = inferred_confidence
                break
        if category == "otros" and any(token in lowered for token in TRANSFER_KEYWORDS):
            category = "transfer"
            transfer_group = "internal_transfer"
            confidence = 1.0
        elif category == "otros" and any(token in lowered for token in CARD_PAYMENT_KEYWORDS):
            category = "card_payment"
            transfer_group = "credit_card_payment"
            confidence = 1.0
    if confidence is None:
        confidence = 0.99 if category != "otros" else 0.2

    metadata = dict(item.get("metadata") or {})
    if item.get("balance") is not None and "balance" not in metadata:
        metadata["balance"] = item["balance"]
    if item.get("saldo") is not None and "balance" not in metadata:
        metadata["balance"] = item["saldo"]
    if item.get("raw_row") and "raw_row" not in metadata:
        metadata["raw_row"] = item["raw_row"]
    if item.get("descripcionAdicional"):
        metadata["descripcion_adicional"] = item["descripcionAdicional"]
    if item.get("codigoFormulario"):
        metadata["codigo_formulario"] = item["codigoFormulario"]
    if item.get("id") and "source_id" not in metadata:
        metadata["source_id"] = item["id"]

    needs_review = item.get("needs_review")
    if needs_review is None:
        needs_review = category == "otros" or confidence < 0.75

    return NormalizedTransaction(
        date=tx_date,
        description=" ".join(str(description).split()),
        amount=amount,
        currency=item.get("currency") or "UYU",
        type=movement_type,
        category=category,
        source=item.get("source") or "itau_api",
        raw_description=item.get("raw_description") or str(description),
        source_file=item.get("source_file") or str(source_path),
        account_id=item.get("account_id") or "itau_account",
        document_type=item.get("document_type") or "itau_movimientos_mes_actual",
        reference=item.get("reference") or item.get("descripcionAdicional"),
        confidence=float(confidence),
        needs_review=bool(needs_review),
        transfer_group=transfer_group,
        metadata=metadata,
    )


def _load_json_transactions(path: Path) -> list[NormalizedTransaction]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []

    rules = load_category_rules()
    items = _extract_payload_items(payload)
    transactions: list[NormalizedTransaction] = []
    for item in items:
        if NORMALIZED_TRANSACTION_REQUIRED_KEYS <= set(item.keys()):
            transactions.append(NormalizedTransaction.from_dict(item))
            continue
        transaction = _build_transaction_from_payload(item, path, rules)
        if transaction:
            transactions.append(transaction)
    return transactions


def _extract_snapshot_date(path: Path) -> Optional[date]:
    match = re.fullmatch(r"data-(\d{4}-\d{2}-\d{2})\.json", path.name)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _select_notifier_data_path(requested_date: Optional[str] = None) -> Optional[Path]:
    notifier_dir = NOTIFIER_DATA_PATH.parent
    snapshots: list[tuple[date, Path]] = []
    if notifier_dir.exists():
        for path in notifier_dir.glob("data-*.json"):
            snapshot_date = _extract_snapshot_date(path)
            if snapshot_date is None:
                continue
            snapshots.append((snapshot_date, path))

    snapshots.sort(key=lambda item: item[0])

    if requested_date:
        requested = _parse_iso_date(requested_date)
        same_month = [
            (snapshot_date, path)
            for snapshot_date, path in snapshots
            if snapshot_date.year == requested.year and snapshot_date.month == requested.month
        ]
        if same_month:
            eligible = [item for item in same_month if item[0] >= requested]
            selected = eligible[-1] if eligible else same_month[-1]
            return selected[1]
        if NOTIFIER_DATA_PATH.exists() and NOTIFIER_DATA_PATH.read_text(encoding="utf-8").strip():
            return NOTIFIER_DATA_PATH
        return None

    if snapshots:
        return snapshots[-1][1]

    if NOTIFIER_DATA_PATH.exists() and NOTIFIER_DATA_PATH.read_text(encoding="utf-8").strip():
        return NOTIFIER_DATA_PATH
    return None


def load_notification_transactions(
    source: Optional[Path] = None,
    requested_date: Optional[str] = None,
) -> tuple[list[NormalizedTransaction], Path, str]:
    if source is not None:
        return _load_json_transactions(source), source, str(source)

    preferred = _select_notifier_data_path(requested_date=requested_date)
    if preferred is not None and preferred.exists() and preferred.read_text(encoding="utf-8").strip():
        transactions = _load_json_transactions(preferred)
        if transactions:
            if requested_date and requested_date not in {transaction.date for transaction in transactions}:
                raise ValueError(
                    f"El data seleccionado ({preferred.name}) no incluye movimientos para {requested_date}."
                )
            return transactions, preferred, "Itaú"

    return (
        load_transactions(FALLBACK_TRANSACTIONS_PATH),
        FALLBACK_TRANSACTIONS_PATH,
        "Archivo normalizado",
    )


def _pick_target_date(
    transactions: Iterable[NormalizedTransaction],
    today: Optional[date] = None,
    requested_date: Optional[str] = None,
) -> tuple[date, Optional[str]]:
    available_dates = sorted({transaction.date for transaction in transactions})
    if not available_dates:
        raise ValueError("No hay movimientos disponibles para generar el mensaje.")

    if requested_date:
        requested = _parse_iso_date(requested_date)
        if requested.isoformat() not in available_dates:
            raise ValueError(f"No hay movimientos para la fecha {requested.isoformat()}.")
        return requested, None

    base_date = today or date.today()
    yesterday = base_date - timedelta(days=1)
    if yesterday.isoformat() in available_dates:
        return yesterday, None

    latest = _parse_iso_date(available_dates[-1])
    return latest, yesterday.isoformat()


def build_daily_digest(
    transactions: list[NormalizedTransaction],
    *,
    today: Optional[date] = None,
    requested_date: Optional[str] = None,
    source_path: Optional[Path] = None,
    source_label: Optional[str] = None,
) -> str:
    target_date, fallback_for = _pick_target_date(transactions, today=today, requested_date=requested_date)
    target_iso = target_date.isoformat()
    day_transactions = [transaction for transaction in transactions if transaction.date == target_iso]
    expenses = [transaction for transaction in day_transactions if _is_reportable_expense(transaction)]
    excluded_expenses = [
        transaction
        for transaction in day_transactions
        if transaction.type == "expense" and transaction.category in EXCLUDED_EXPENSE_CATEGORIES
    ]
    incomes = [transaction for transaction in day_transactions if transaction.type == "income"]

    expense_totals: dict[str, float] = defaultdict(float)
    excluded_totals: dict[str, float] = defaultdict(float)
    income_totals: dict[str, float] = defaultdict(float)
    category_totals: dict[tuple[str, str], float] = defaultdict(float)
    excluded_category_totals: dict[tuple[str, str], float] = defaultdict(float)
    closing_balances: dict[str, float] = {}

    for transaction in expenses:
        expense_totals[transaction.currency] += abs(transaction.amount)
        category_totals[(transaction.currency, transaction.category)] += abs(transaction.amount)

    for transaction in excluded_expenses:
        excluded_totals[transaction.currency] += abs(transaction.amount)
        excluded_category_totals[(transaction.currency, transaction.category)] += abs(transaction.amount)

    for transaction in incomes:
        income_totals[transaction.currency] += transaction.amount

    for transaction in day_transactions:
        balance = _extract_balance(transaction)
        if balance is not None:
            closing_balances[transaction.currency] = balance

    net_totals: dict[str, float] = defaultdict(float)
    for transaction in day_transactions:
        net_totals[transaction.currency] += transaction.amount

    lines = [
        f"🌅 Resumen de {_format_day(target_date)}",
    ]
    if fallback_for:
        lines.append(
            f"📌 No encontré movimientos para {fallback_for}, así que te muestro el último día disponible."
        )
    if source_label:
        lines.append(f"🗂️ Fuente: {source_label}")
    elif source_path:
        lines.append(f"🗂️ Fuente: {source_path}")

    _append_section_header(lines, "📆 DÍA ANALIZADO")
    if expenses:
        lines.append("💸 Gastos del día")
        for currency, total in sorted(expense_totals.items()):
            expense_count = sum(1 for transaction in expenses if transaction.currency == currency)
            lines.append(
                f"• {currency}: {_format_money(total, currency)} en {_format_movement_count(expense_count)}"
            )
    else:
        lines.append("💸 No hubo gastos registrados para ese día.")

    if incomes:
        lines.append("")
        lines.append("💚 Ingresos y devoluciones")
        for currency, total in sorted(income_totals.items()):
            lines.append(f"• {currency}: {_format_money(total, currency)}")

    if category_totals:
        lines.append("")
        lines.append("🧾 En qué se fue")
        ranked_categories = sorted(category_totals.items(), key=lambda item: item[1], reverse=True)
        for (currency, category), total in ranked_categories:
            lines.append(f"• {_humanize_category(category)} ({currency}): {_format_money(total, currency)}")

        lines.append("")
        lines.append("🧠 Lectura del día")
        for currency in sorted(expense_totals):
            currency_categories = [
                ((item_currency, item_category), total)
                for (item_currency, item_category), total in ranked_categories
                if item_currency == currency
            ]
            top_category = currency_categories[0] if currency_categories else None
            top_movement = max(
                (transaction for transaction in expenses if transaction.currency == currency),
                key=lambda item: abs(item.amount),
                default=None,
            )
            if top_category is not None:
                lines.append(
                    f"• {currency}: la categoría más pesada fue {_humanize_category(top_category[0][1]).lower()} con {_format_money(top_category[1], currency)}"
                )
            if top_movement is not None:
                lines.append(
                    f"• {currency}: el gasto más grande fue {_prettify_description(top_movement.description)} por {_format_money(top_movement.amount, currency)}"
                )

    if excluded_category_totals:
        lines.append("")
        lines.append("🔁 Movimientos internos y pagos")
        ranked_excluded_categories = sorted(excluded_category_totals.items(), key=lambda item: item[1], reverse=True)
        for (currency, category), total in ranked_excluded_categories:
            lines.append(f"• {_humanize_category(category)} ({currency}): {_format_money(total, currency)}")

    outgoing_transactions = sorted(
        [transaction for transaction in day_transactions if transaction.type == "expense"],
        key=lambda item: abs(item.amount),
        reverse=True,
    )
    if outgoing_transactions:
        lines.append("")
        lines.append("🔎 Detalle de salidas")
        for transaction in outgoing_transactions:
            extra_note = ""
            if transaction.category in EXCLUDED_EXPENSE_CATEGORIES:
                extra_note = " [no contado como gasto del día]"
            lines.append(
                f"• {_prettify_description(transaction.description)} ({_humanize_category(transaction.category)}): {_format_money(transaction.amount, transaction.currency)}{extra_note}"
            )

    trailing_start = target_date - timedelta(days=6)
    trailing_expenses = [
        transaction
        for transaction in transactions
        if _is_reportable_expense(transaction)
        and trailing_start <= _parse_iso_date(transaction.date) <= target_date
    ]
    trailing_totals: dict[str, float] = defaultdict(float)
    trailing_daily_totals: dict[tuple[str, str], float] = defaultdict(float)
    trailing_daily_counts: dict[tuple[str, str], int] = defaultdict(int)
    trailing_category_totals: dict[tuple[str, str], float] = defaultdict(float)

    for transaction in trailing_expenses:
        trailing_totals[transaction.currency] += abs(transaction.amount)
        trailing_daily_totals[(transaction.date, transaction.currency)] += abs(transaction.amount)
        trailing_daily_counts[(transaction.date, transaction.currency)] += 1
        trailing_category_totals[(transaction.currency, transaction.category)] += abs(transaction.amount)

    if trailing_expenses:
        _append_section_header(lines, "🗓️ ÚLTIMOS 7 DÍAS")
        lines.append(f"📅 Período: {trailing_start.isoformat()} a {target_iso}")
        lines.append("💸 Gastos de la semana")
        for currency, total in sorted(trailing_totals.items()):
            expense_count = sum(1 for transaction in trailing_expenses if transaction.currency == currency)
            lines.append(
                f"• {currency}: {_format_money(total, currency)} en {_format_movement_count(expense_count)}"
            )

        lines.append("")
        lines.append("🧠 Lectura de la semana")
        for currency, total in sorted(trailing_totals.items()):
            currency_expenses = [transaction for transaction in trailing_expenses if transaction.currency == currency]
            currency_categories = sorted(
                [
                    ((item_currency, item_category), amount)
                    for (item_currency, item_category), amount in trailing_category_totals.items()
                    if item_currency == currency
                ],
                key=lambda item: item[1],
                reverse=True,
            )
            currency_daily_totals = sorted(
                [
                    ((tx_date, item_currency), amount)
                    for (tx_date, item_currency), amount in trailing_daily_totals.items()
                    if item_currency == currency
                ],
                key=lambda item: item[1],
                reverse=True,
            )
            active_days = len({transaction.date for transaction in currency_expenses}) or 1
            lines.append(
                f"• {currency}: promedio por día con gasto {_format_money(total / active_days, currency)}"
            )
            if currency_daily_totals:
                strongest_day = currency_daily_totals[0]
                lines.append(
                    f"• {currency}: el día más cargado fue {strongest_day[0][0]} con {_format_money(strongest_day[1], currency)}"
                )
            if currency_categories:
                top_category = currency_categories[0]
                lines.append(
                    f"• {currency}: la categoría dominante fue {_humanize_category(top_category[0][1]).lower()} con {_format_money(top_category[1], currency)}"
                )

        lines.append("")
        lines.append("🧾 En qué se fue en la semana")
        ranked_week_categories = sorted(trailing_category_totals.items(), key=lambda item: item[1], reverse=True)
        for (currency, category), total in ranked_week_categories:
            lines.append(f"• {_humanize_category(category)} ({currency}): {_format_money(total, currency)}")

        lines.append("")
        lines.append("🗓️ Día por día")
        ranked_days = sorted(trailing_daily_totals.items(), key=lambda item: item[0][0], reverse=True)
        for (tx_date, currency), total in ranked_days:
            expense_count = trailing_daily_counts[(tx_date, currency)]
            lines.append(
                f"• {tx_date} ({currency}): {_format_money(total, currency)} en {_format_movement_count(expense_count)}"
            )

        top_week_expenses = sorted(trailing_expenses, key=lambda item: abs(item.amount), reverse=True)[:5]
        if top_week_expenses:
            lines.append("")
            lines.append("🔎 Movimientos más pesados de la semana")
            for transaction in top_week_expenses:
                lines.append(
                    f"• {transaction.date}: {_prettify_description(transaction.description)} ({_humanize_category(transaction.category)}): {_format_money(transaction.amount, transaction.currency)}"
                )

    if closing_balances:
        lines.append("")
        lines.append("🏦 Saldo al cierre")
        for currency, balance in sorted(closing_balances.items()):
            lines.append(f"• {currency}: {_format_money(balance, currency)}")
    if net_totals:
        lines.append("")
        lines.append("📊 Movimiento neto del día")
        for currency, total in sorted(net_totals.items()):
            lines.append(f"• {currency}: {_format_signed_money(total, currency)}")

    return "\n".join(lines)


def main() -> None:
    args = _parse_args()
    today = _parse_iso_date(args.today) if args.today else None
    try:
        transactions, source_path, source_label = load_notification_transactions(
            args.source,
            requested_date=args.date,
        )
        message = build_daily_digest(
            transactions,
            today=today,
            requested_date=args.date,
            source_path=source_path,
            source_label=source_label,
        )
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print(message)


if __name__ == "__main__":
    main()
