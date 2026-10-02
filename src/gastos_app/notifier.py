from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional

from gastos_app.budget import (
    budget_status,
    current_period_range,
    instalment_commitments,
    overspending_alerts,
    split_fixed_variable,
)
from gastos_app.card_movements import parse_card_payload
from gastos_app.classification import (
    apply_transaction_override,
    infer_category_from_candidates,
    is_refund,
    looks_misfiled,
)
from gastos_app.config import ROOT_DIR, SAVINGS_CATEGORIES
from gastos_app.models import NormalizedTransaction
from gastos_app.normalization import CARD_PAYMENT_KEYWORDS, TRANSFER_KEYWORDS
from gastos_app.storage import load_category_rules, load_transactions


@dataclass
class OutgoingMessage:
    """Un mensaje a enviar, con su adjunto opcional.

    Se puede desempaquetar como `(kind, text)` para que todo el codigo que ya
    trataba los mensajes como tuplas siga funcionando sin cambios.
    """

    kind: str
    text: str
    image_path: Optional[Path] = None

    def __iter__(self):
        return iter((self.kind, self.text))


NOTIFIER_DATA_PATH = ROOT_DIR / "src" / "notifier" / "data" / "data.json"
REPORTS_DIR = ROOT_DIR / "data" / "reports"
FALLBACK_TRANSACTIONS_PATH = ROOT_DIR / "data" / "normalized" / "transactions.json"
# Ni el pago de tarjeta ni un traspaso propio son gasto. Tampoco el giro para la
# casa: ese es plata que se convierte en un activo, y se muestra aparte para que
# no desaparezca del informe.
EXCLUDED_EXPENSE_CATEGORIES = {"transfer", "card_payment"} | SAVINGS_CATEGORIES

# El resumen semanal sale una sola vez por semana, el lunes, y cubre la semana
# lunes-domingo ya cerrada. Periodos cerrados y sin superposicion: importa porque
# sobre la misma ventana se calcula lo que hay que cobrarle a la pareja.
WEEKLY_REPORT_WEEKDAY = 0

# El informe quincenal sale el 1 y el 16, y cubre la quincena natural ya cerrada
# (1-15 y 16-fin de mes). Se eligieron quincenas naturales y no periodos de 14
# dias corridos por una razon concreta: Itaú solo devuelve el mes en curso, y una
# quincena natural nunca cruza de mes, asi que nunca puede faltar un snapshot y
# dejar el total corto. De paso las fechas son siempre las mismas y los periodos
# se pueden comparar entre meses.
FORTNIGHT_REPORT_DAYS = (1, 16)
FORTNIGHT_SPLIT_DAY = 16
MAX_FORTNIGHT_MOVEMENTS = 10
BAR_WIDTH = 10

# Categorias que se dividen con la pareja.
SHARED_CATEGORIES = ("supermercado", "delivery")
SHARED_CATEGORY_ICONS = {"supermercado": "🛒", "delivery": "🛵"}
DEFAULT_SHARED_SPLIT = 0.5
SHARED_SPLIT_ENV_VAR = "GASTOS_SHARED_SPLIT"

SEPARATOR = "━━━━━━━━━━━━━━━"
MAX_DAILY_MOVEMENTS = 8
MAX_WEEKLY_MOVEMENTS = 5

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
    "devoluciones": "Devoluciones",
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
    parser.add_argument(
        "--only",
        choices=("daily", "shared", "fortnight"),
        help="Muestra solo uno de los mensajes: diario, compartido o informe quincenal.",
    )
    parser.add_argument(
        "--force-weekly",
        action="store_true",
        help="Arma el bloque semanal y el mensaje compartido aunque hoy no sea lunes.",
    )
    parser.add_argument(
        "--force-fortnight",
        action="store_true",
        help="Arma el informe quincenal aunque hoy no sea 1 ni 16.",
    )
    return parser.parse_args()


def _parse_iso_date(value: str) -> date:
    return date.fromisoformat(value)


def _format_day(value: date) -> str:
    return f"{WEEKDAY_NAMES[value.weekday()]} {value.day} de {MONTH_NAMES[value.month]}"


def _format_short_day(value: date) -> str:
    return f"{WEEKDAY_NAMES[value.weekday()][:3]} {value.day}"


def _format_week_range(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{start.day} al {end.day} de {MONTH_NAMES[end.month]}"
    return f"{start.day} de {MONTH_NAMES[start.month]} al {end.day} de {MONTH_NAMES[end.month]}"


def previous_week_range(reference: date) -> tuple[date, date]:
    """Semana lunes-domingo cerrada inmediatamente anterior a `reference`."""
    current_monday = reference - timedelta(days=reference.weekday())
    start = current_monday - timedelta(days=7)
    return start, start + timedelta(days=6)


def is_weekly_report_day(reference: date) -> bool:
    return reference.weekday() == WEEKLY_REPORT_WEEKDAY


def _last_day_of_month(year: int, month: int) -> date:
    first_of_next = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first_of_next - timedelta(days=1)


def fortnight_range(reference: date) -> tuple[date, date]:
    """Quincena natural cerrada inmediatamente anterior a `reference`.

    Del 16 en adelante devuelve la primera quincena del mes en curso; antes del
    16, la segunda del mes anterior. Nunca devuelve la quincena en curso: un
    periodo abierto todavia puede sumar movimientos y el informe quedaria viejo
    apenas se manda.
    """
    if reference.day >= FORTNIGHT_SPLIT_DAY:
        return date(reference.year, reference.month, 1), date(reference.year, reference.month, 15)

    previous_month_end = date(reference.year, reference.month, 1) - timedelta(days=1)
    return (
        date(previous_month_end.year, previous_month_end.month, FORTNIGHT_SPLIT_DAY),
        previous_month_end,
    )


def previous_fortnight_range(start: date) -> tuple[date, date]:
    """La misma mitad del mes anterior a la quincena que empieza en `start`.

    No se compara con la quincena inmediatamente anterior: el alquiler y las
    cuentas grandes caen los primeros dias del mes, asi que 1-15 contra 16-fin
    siempre da un salto enorme que no dice nada.
    """
    previous_month_end = date(start.year, start.month, 1) - timedelta(days=1)
    if start.day >= FORTNIGHT_SPLIT_DAY:
        return (
            date(previous_month_end.year, previous_month_end.month, FORTNIGHT_SPLIT_DAY),
            previous_month_end,
        )
    return (
        date(previous_month_end.year, previous_month_end.month, 1),
        date(previous_month_end.year, previous_month_end.month, FORTNIGHT_SPLIT_DAY - 1),
    )


def is_fortnight_report_day(reference: date) -> bool:
    return reference.day in FORTNIGHT_REPORT_DAYS


def _format_fortnight_range(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{start.day} al {end.day} de {MONTH_NAMES[end.month]}"
    return f"{start.day} de {MONTH_NAMES[start.month]} al {end.day} de {MONTH_NAMES[end.month]}"


def _format_percent(fraction: float, *, decimals: int = 1, signed: bool = False) -> str:
    """Porcentaje con coma decimal, igual que los montos."""
    rendered = f"{fraction * 100:+.{decimals}f}" if signed else f"{fraction * 100:.{decimals}f}"
    return f"{rendered.replace('.', ',')}%"


def _bar(fraction: float, width: int = BAR_WIDTH) -> str:
    """Barra de texto. Un gasto que existe nunca se dibuja vacio."""
    filled = int(round(max(0.0, min(1.0, fraction)) * width))
    if fraction > 0:
        filled = max(1, filled)
    return "▓" * filled + "░" * (width - filled)


def _format_money(amount: float, currency: str, *, cents: bool = True) -> str:
    symbol = "US$" if currency == "USD" else "$" if currency == "UYU" else f"{currency} "
    template = f"{abs(amount):,.2f}" if cents else f"{abs(round(amount)):,.0f}"
    rendered = template.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{symbol}{rendered}"


def _format_signed_money(amount: float, currency: str, *, cents: bool = True) -> str:
    sign = "+" if amount > 0 else "-" if amount < 0 else ""
    return f"{sign}{_format_money(amount, currency, cents=cents)}"


def _humanize_category(category: str) -> str:
    return CATEGORY_LABELS.get(category, category.replace("_", " ").capitalize())


# El extracto de Itau antepone el tipo de operacion y el procesador de pagos a
# cada descripcion ("COMPRA      DLO*PedidosY"). Para leer el mensaje en el celular
# solo interesa el comercio.
DESCRIPTION_NOISE_PREFIXES = ("compra", "cpra", "deb.", "debito", "débito")
DESCRIPTION_PROCESSOR_PREFIXES = ("dlo*", "dl*", "mpg*", "pp*", "pay*")
TRAILING_ID_PATTERN = re.compile(r"\d{5,}$")

# Itau recorta la razon social a lo que le entra en el campo. Agrega aca los
# comercios que aparecen seguido y quedan ilegibles.
MERCHANT_ALIASES = {
    "pedidosy": "PedidosYa",
    "uber rid": "Uber",
    "uber rides": "Uber",
    "uber trip": "Uber",
}


def _prettify_description(description: str) -> str:
    collapsed = " ".join(description.split())
    cleaned = collapsed

    for prefix in DESCRIPTION_NOISE_PREFIXES:
        if cleaned.lower().startswith(f"{prefix} "):
            cleaned = cleaned[len(prefix) :].strip()
            break

    for prefix in DESCRIPTION_PROCESSOR_PREFIXES:
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            break

    cleaned = TRAILING_ID_PATTERN.sub("", cleaned).strip()
    cleaned = " ".join(cleaned.replace("*", " ").split())

    if not cleaned:
        cleaned = collapsed
    alias = MERCHANT_ALIASES.get(cleaned.lower())
    if alias:
        return alias
    if cleaned.isupper():
        return cleaned.title()
    return cleaned


def _is_refund(transaction: NormalizedTransaction) -> bool:
    return transaction.transfer_group == "refund"


def _is_reportable_expense(transaction: NormalizedTransaction) -> bool:
    return transaction.type == "expense" and transaction.category not in EXCLUDED_EXPENSE_CATEGORIES


def _accumulate_expenses(
    transactions: Iterable[NormalizedTransaction],
) -> tuple[dict[str, float], dict[tuple[str, str], float], list[NormalizedTransaction]]:
    """Totales de gasto por moneda y por categoria, netos de devoluciones.

    Una devolucion de IVA o un reverso de compra entra a la cuenta como credito
    pero no es un ingreso: es parte de ese gasto que volvio. Se resta de la
    categoria que lo origino, asi el total del periodo es lo que realmente
    salio del bolsillo.
    """
    totals: dict[str, float] = defaultdict(float)
    by_category: dict[tuple[str, str], float] = defaultdict(float)
    refunds: list[NormalizedTransaction] = []

    for transaction in transactions:
        if _is_refund(transaction):
            refunds.append(transaction)
            totals[transaction.currency] -= abs(transaction.amount)
            by_category[(transaction.currency, transaction.category)] -= abs(transaction.amount)
        elif _is_reportable_expense(transaction):
            totals[transaction.currency] += abs(transaction.amount)
            by_category[(transaction.currency, transaction.category)] += abs(transaction.amount)

    return dict(totals), dict(by_category), refunds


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
    """Descripciones a probar, de la mas informativa a la mas pobre.

    En los traspasos Itau manda la contraparte en `descripcionAdicional`
    ("Carolina Quevedo - Otro", "trabajo electricista - Otro"): es el unico dato
    que distingue un traspaso de otro, asi que se prueba primero. Si fuera al
    final nunca llegaria a usarse, porque la descripcion sola ya matchea
    "traspaso" y corta la busqueda.
    """
    candidates: list[str] = []
    cleaned_description = " ".join(str(description).split())
    cleaned_additional = " ".join(str(additional_description or "").split())

    if cleaned_additional:
        candidates.append(f"{cleaned_description} {cleaned_additional}")
        if "-" in cleaned_additional:
            trailing_fragment = cleaned_additional.rsplit("-", 1)[-1].strip()
            if trailing_fragment:
                candidates.append(f"{cleaned_description} {trailing_fragment}")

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
    currency = item.get("currency") or "UYU"
    classification_candidates = _build_classification_candidates(str(description), additional_description)
    lowered = " ".join(classification_candidates[0].lower().split())
    if not category:
        category, confidence = infer_category_from_candidates(
            classification_candidates,
            movement_type,
            rules,
            amount=amount,
            currency=currency,
        )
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

    if transfer_group is None and is_refund(str(description)):
        transfer_group = "refund"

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
        needs_review = (
            category == "otros"
            or confidence < 0.75
            or looks_misfiled(movement_type, category, transfer_group)
        )

    return NormalizedTransaction(
        date=tx_date,
        description=" ".join(str(description).split()),
        amount=amount,
        currency=currency,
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
            transactions.append(apply_transaction_override(transaction, rules))
    return transactions


def _card_transaction(movement: dict[str, Any], source_path: Path, rules) -> Optional[NormalizedTransaction]:
    tx_date = movement.get("date")
    description = " ".join(str(movement.get("description") or "").split())
    amount = _coerce_float(movement.get("amount"))
    if not tx_date or not description or amount is None:
        return None

    movement_type = movement.get("type") or ("income" if amount > 0 else "expense")
    currency = movement.get("currency") or "UYU"
    category, confidence = infer_category_from_candidates(
        [description], movement_type, rules, amount=amount, currency=currency
    )

    metadata: dict[str, Any] = {"raw_row": movement.get("raw_row") or []}
    if movement.get("instalment"):
        metadata["instalment"] = movement["instalment"]

    return NormalizedTransaction(
        date=tx_date,
        description=description,
        amount=amount,
        currency=currency,
        type=movement_type,
        category=category,
        source="itau_tarjeta",
        raw_description=description,
        source_file=str(source_path),
        account_id="itau_tarjeta_credito",
        document_type="itau_tarjeta_movimientos_actuales",
        reference=None,
        confidence=float(confidence),
        needs_review=category == "otros"
        or confidence < 0.75
        or looks_misfiled(movement_type, category),
        transfer_group="refund" if is_refund(description) else None,
        metadata=metadata,
    )


def load_card_transactions() -> list[NormalizedTransaction]:
    """Consumos de tarjeta de todos los snapshots, sin duplicados.

    Cada snapshot trae el ciclo entero, asi que dos corridas seguidas repiten los
    mismos consumos: se deduplican por id. Los consumos SI cuentan como gasto, y
    no hay doble conteo con el pago de la tarjeta porque `card_payment` sigue
    excluido del total.
    """
    directory = NOTIFIER_DATA_PATH.parent
    if not directory.exists():
        return []

    rules = load_category_rules()
    deduped: dict[str, NormalizedTransaction] = {}
    for path in sorted(directory.glob("tarjeta-*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        # El scraper guarda los movimientos ya parseados, pero se rehacen desde
        # el payload crudo cuando esta: asi un arreglo en el parser se aplica a
        # los snapshots viejos sin volver a entrar al banco.
        movements = parse_card_payload(payload.get("payload")) or payload.get("movements") or []
        for movement in movements:
            if not isinstance(movement, dict):
                continue
            transaction = _card_transaction(movement, path, rules)
            if transaction is not None:
                deduped[transaction.id] = apply_transaction_override(transaction, rules)
    return list(deduped.values())


def _extract_snapshot_date(path: Path) -> Optional[date]:
    match = re.fullmatch(r"data-(\d{4}-\d{2}-\d{2})\.json", path.name)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _snapshot_paths() -> list[tuple[date, Path]]:
    notifier_dir = NOTIFIER_DATA_PATH.parent
    snapshots: list[tuple[date, Path]] = []
    if notifier_dir.exists():
        for path in notifier_dir.glob("data-*.json"):
            snapshot_date = _extract_snapshot_date(path)
            if snapshot_date is None:
                continue
            snapshots.append((snapshot_date, path))

    snapshots.sort(key=lambda item: item[0])
    return snapshots


def _select_notifier_data_path(requested_date: Optional[str] = None) -> Optional[Path]:
    snapshots = _snapshot_paths()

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


def _previous_month_transactions(source: Path) -> list[NormalizedTransaction]:
    """Movimientos del ultimo snapshot del mes anterior al de `source`."""
    source_date = _extract_snapshot_date(source)
    if source_date is None:
        return []
    first_of_month = source_date.replace(day=1)
    previous = [path for snapshot_date, path in _snapshot_paths() if snapshot_date < first_of_month]
    if not previous:
        return []
    return _load_json_transactions(previous[-1])


def load_notification_transactions(
    source: Optional[Path] = None,
    requested_date: Optional[str] = None,
) -> tuple[list[NormalizedTransaction], Path, str]:
    if source is not None:
        transactions = _load_json_transactions(source)
        # El snapshot trae solo el mes en curso: el 1 (y los dias siguientes
        # hasta que entra el primer movimiento) viene vacio y "ayer" quedo en el
        # snapshot del mes pasado. Sin esto la corrida diaria muere sin mensaje.
        return _previous_month_transactions(source) + transactions, source, str(source)

    preferred = _select_notifier_data_path(requested_date=requested_date)
    if preferred is not None and preferred.exists() and preferred.read_text(encoding="utf-8").strip():
        transactions = _load_json_transactions(preferred)
        if transactions:
            transactions = transactions + load_card_transactions()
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


def _months_in_range(start: date, end: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def load_range_transactions(start: date, end: date) -> tuple[list[NormalizedTransaction], list[str]]:
    """Junta los movimientos de `[start, end]` desde los snapshots de Itaú.

    Cada snapshot trae unicamente el mes en curso, asi que una semana a caballo de
    dos meses necesita el ultimo snapshot de cada mes involucrado. Devuelve tambien
    los avisos por meses sin snapshot: sin eso el total de la semana queda corto en
    silencio, y sobre ese total se calcula lo que hay que cobrar.
    """
    snapshots = _snapshot_paths()
    latest_by_month: dict[tuple[int, int], Path] = {}
    for snapshot_date, path in snapshots:
        latest_by_month[(snapshot_date.year, snapshot_date.month)] = path

    collected: list[NormalizedTransaction] = []
    missing: list[str] = []
    for year, month in _months_in_range(start, end):
        path = latest_by_month.get((year, month))
        if path is None:
            missing.append(f"{MONTH_NAMES[month]} {year}")
            continue
        collected.extend(_load_json_transactions(path))

    if not snapshots:
        collected = load_transactions(FALLBACK_TRANSACTIONS_PATH)
        missing = []

    # Los consumos de tarjeta no vienen del snapshot de la cuenta: son casi un
    # cuarto del gasto y sin esto el periodo queda corto en ese monto.
    collected.extend(load_card_transactions())

    in_range = [
        transaction
        for transaction in collected
        if start <= _parse_iso_date(transaction.date) <= end
    ]

    notes: list[str] = []
    if missing:
        notes.append(
            f"Faltan datos de {', '.join(missing)}: el total de la semana puede quedar corto."
        )
    return in_range, notes


def resolve_shared_split(explicit: Optional[float] = None) -> float:
    """Proporcion de los gastos compartidos que le toca a la pareja."""
    if explicit is not None:
        value = explicit
    else:
        raw = os.environ.get(SHARED_SPLIT_ENV_VAR, "").strip()
        if not raw:
            return DEFAULT_SHARED_SPLIT
        try:
            value = float(raw.replace(",", "."))
        except ValueError:
            return DEFAULT_SHARED_SPLIT

    if value > 1:
        value = value / 100
    if not 0 < value <= 1:
        return DEFAULT_SHARED_SPLIT
    return value


def _format_share_label(split: float) -> str:
    if abs(split - 0.5) < 1e-9:
        return "la mitad"
    return f"el {split * 100:.0f}%"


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


def _movement_lines(
    movements: list[NormalizedTransaction],
    *,
    limit: int,
    with_day: bool = False,
    show_rest: bool = True,
) -> list[str]:
    ordered = sorted(movements, key=lambda item: abs(item.amount), reverse=True)
    lines: list[str] = []
    for transaction in ordered[:limit]:
        prefix = f"{_format_short_day(_parse_iso_date(transaction.date))} · " if with_day else ""
        lines.append(
            f"• {prefix}{_prettify_description(transaction.description)} "
            f"{_format_money(transaction.amount, transaction.currency, cents=False)} "
            f"· {_humanize_category(transaction.category).lower()}"
        )

    rest = ordered[limit:]
    if rest and show_rest:
        rest_totals: dict[str, float] = defaultdict(float)
        for transaction in rest:
            rest_totals[transaction.currency] += abs(transaction.amount)
        rendered = " · ".join(
            _format_money(total, currency, cents=False) for currency, total in sorted(rest_totals.items())
        )
        plural = "s" if len(rest) != 1 else ""
        lines.append(f"• +{len(rest)} movimiento{plural} más por {rendered}")
    return lines


def _category_lines(
    category_totals: dict[tuple[str, str], float],
    *,
    share_base: Optional[dict[str, float]] = None,
) -> list[str]:
    ranked = sorted(category_totals.items(), key=lambda item: item[1], reverse=True)
    lines: list[str] = []
    for (currency, category), total in ranked:
        # Una categoria puede quedar negativa si en el periodo hubo mas
        # devoluciones que gastos: ahi el signo es la informacion.
        amount = (
            _format_money(total, currency, cents=False)
            if total >= 0
            else _format_signed_money(total, currency, cents=False)
        )
        rendered = f"• {_humanize_category(category)} {amount}"
        base = (share_base or {}).get(currency)
        if base and total >= 0:
            rendered = f"{rendered} · {_format_percent(total / base, decimals=0)}"
        lines.append(rendered)
    return lines


def _build_weekly_section(
    transactions: Iterable[NormalizedTransaction],
    week_start: date,
    week_end: date,
    *,
    notes: Iterable[str] = (),
) -> list[str]:
    in_week = [
        transaction
        for transaction in transactions
        if week_start <= _parse_iso_date(transaction.date) <= week_end
    ]
    expenses = [transaction for transaction in in_week if _is_reportable_expense(transaction)]

    lines = [f"🗓️ SEMANA {_format_week_range(week_start, week_end)}"]
    if not expenses:
        lines.append("Sin gastos registrados en la semana.")
        # El aviso de datos faltantes vale sobre todo aca: sin el, una semana
        # incompleta se lee como una semana sin gastos.
        for note in notes:
            lines.append(f"⚠️ {note}")
        return lines

    totals, category_totals, _refunds = _accumulate_expenses(in_week)
    daily_totals: dict[tuple[str, str], float] = defaultdict(float)
    for transaction in expenses:
        daily_totals[(transaction.date, transaction.currency)] += abs(transaction.amount)

    span_days = (week_end - week_start).days + 1
    for currency, total in sorted(totals.items()):
        count = sum(1 for transaction in expenses if transaction.currency == currency)
        lines.append(
            f"💸 Total {_format_money(total, currency, cents=False)}"
            f" · {_format_movement_count(count)}"
            f" · {_format_money(total / span_days, currency, cents=False)}/día"
        )
    for note in notes:
        lines.append(f"⚠️ {note}")

    _append_section_header(lines, "🧾 Categorías")
    lines.extend(_category_lines(category_totals, share_base=totals))

    heaviest_day = max(daily_totals.items(), key=lambda item: item[1])
    (heaviest_date, heaviest_currency), heaviest_total = heaviest_day
    lines.append("")
    lines.append(
        f"📅 Día más caro: {_format_day(_parse_iso_date(heaviest_date))}"
        f" con {_format_money(heaviest_total, heaviest_currency, cents=False)}"
    )

    _append_section_header(lines, "🔎 Los más pesados de la semana")
    lines.extend(_movement_lines(expenses, limit=MAX_WEEKLY_MOVEMENTS, with_day=True, show_rest=False))
    return lines


def fortnight_breakdown(
    transactions: Iterable[NormalizedTransaction],
    start: date,
    end: date,
) -> dict[str, dict[str, Any]]:
    """Datos del informe quincenal, por moneda y ya ordenados de mayor a menor.

    Devuelve la estructura cruda para que el mensaje de texto y la imagen se
    armen del mismo lugar y no puedan mostrar numeros distintos.
    """
    in_range = [
        transaction
        for transaction in transactions
        if start <= _parse_iso_date(transaction.date) <= end
    ]
    totals, category_totals, refunds = _accumulate_expenses(in_range)

    excluded_totals: dict[tuple[str, str], float] = defaultdict(float)
    savings_totals: dict[str, float] = defaultdict(float)
    for transaction in in_range:
        if transaction.type != "expense":
            continue
        if transaction.category in SAVINGS_CATEGORIES:
            savings_totals[transaction.currency] += abs(transaction.amount)
        elif transaction.category in EXCLUDED_EXPENSE_CATEGORIES:
            excluded_totals[(transaction.currency, transaction.category)] += abs(transaction.amount)

    span_days = (end - start).days + 1
    breakdown: dict[str, dict[str, Any]] = {}
    for currency, total in totals.items():
        categories = sorted(
            (
                (category, amount)
                for (item_currency, category), amount in category_totals.items()
                if item_currency == currency
            ),
            key=lambda item: item[1],
            reverse=True,
        )
        movements = sorted(
            (
                transaction
                for transaction in in_range
                if transaction.currency == currency and _is_reportable_expense(transaction)
            ),
            key=lambda transaction: abs(transaction.amount),
            reverse=True,
        )
        breakdown[currency] = {
            "total": total,
            "span_days": span_days,
            "per_day": total / span_days if span_days else 0.0,
            "movement_count": len(movements),
            "categories": categories,
            "movements": movements,
            "refunds": [item for item in refunds if item.currency == currency],
            "savings": savings_totals.get(currency, 0.0),
            "excluded": sorted(
                (
                    (category, amount)
                    for (item_currency, category), amount in excluded_totals.items()
                    if item_currency == currency
                ),
                key=lambda item: item[1],
                reverse=True,
            ),
        }
    return breakdown


def _share(amount: float, total: float) -> float:
    return amount / total if total else 0.0


def build_fortnight_digest(
    transactions: Iterable[NormalizedTransaction],
    *,
    today: Optional[date] = None,
    fortnight: Optional[tuple[date, date]] = None,
    previous_transactions: Optional[Iterable[NormalizedTransaction]] = None,
    notes: Iterable[str] = (),
) -> Optional[str]:
    """Informe de la quincena cerrada: categorias y movimientos de mayor a menor.

    Devuelve `None` cuando no hubo gastos y no hay nada que avisar.
    """
    start, end = fortnight or fortnight_range(today or date.today())
    breakdown = fortnight_breakdown(transactions, start, end)

    header = f"📊 QUINCENA · {_format_fortnight_range(start, end)}"
    if not breakdown:
        if not notes:
            return None
        return "\n".join([header, "", "Sin gastos registrados en la quincena."]
                         + [f"⚠️ {note}" for note in notes])

    previous_totals: dict[str, float] = {}
    if previous_transactions is not None:
        previous_start, previous_end = previous_fortnight_range(start)
        previous_totals = {
            currency: data["total"]
            for currency, data in fortnight_breakdown(
                previous_transactions, previous_start, previous_end
            ).items()
        }

    lines = [header]
    for currency in sorted(breakdown):
        data = breakdown[currency]
        total = data["total"]
        if len(breakdown) > 1:
            lines.append("")
            lines.append(f"💱 {currency}")

        lines.append("")
        lines.append(
            f"💸 {_format_money(total, currency, cents=False)}"
            f" · {_format_movement_count(data['movement_count'])}"
            f" · {_format_money(data['per_day'], currency, cents=False)}/día"
        )

        previous_total = previous_totals.get(currency)
        if previous_total:
            delta = _share(total - previous_total, previous_total)
            arrow = "📈" if delta > 0 else "📉" if delta < 0 else "➡️"
            lines.append(
                f"{arrow} {_format_percent(delta, decimals=0, signed=True)}"
                f" vs {_format_fortnight_range(previous_start, previous_end)}"
                f" ({_format_money(previous_total, currency, cents=False)})"
            )

        if data.get("savings"):
            lines.append(
                f"🏠 Ahorro e inversión {_format_money(data['savings'], currency, cents=False)}"
                " · no cuenta como gasto"
            )

        refunds = data["refunds"]
        if refunds:
            refunded = sum(abs(item.amount) for item in refunds)
            lines.append(
                f"↩️ Devoluciones {_format_money(refunded, currency, cents=False)}"
                f" · {_format_movement_count(len(refunds))} · ya descontadas"
            )

        _append_section_header(lines, "🧾 CATEGORÍAS")
        for category, amount in data["categories"]:
            share = _share(amount, total)
            lines.append(
                f"{_bar(share)} {_humanize_category(category)}"
                f" {_format_signed_money(amount, currency, cents=False) if amount < 0 else _format_money(amount, currency, cents=False)}"
                f" · {_format_percent(share)}"
            )

        # Lo decidible primero: el total de arriba mezcla el alquiler, que este
        # mes no se podia mover, con el delivery, que si.
        split = split_fixed_variable(
            [item for item in transactions if start <= _parse_iso_date(item.date) <= end]
        ).get(currency)
        if split and split["total"]:
            _append_section_header(lines, "⚖️ FIJO VS DECIDIBLE")
            lines.append(
                f"{_bar(split['fixed_share'])} Fijo"
                f" {_format_money(split['fixed'], currency, cents=False)}"
                f" · {_format_percent(split['fixed_share'])}"
            )
            lines.append(
                f"{_bar(split['variable_share'])} Decidible"
                f" {_format_money(split['variable'], currency, cents=False)}"
                f" · {_format_percent(split['variable_share'])}"
            )

        movements = data["movements"]
        if movements:
            _append_section_header(lines, f"🔎 LOS {min(len(movements), MAX_FORTNIGHT_MOVEMENTS)} MÁS PESADOS")
            for transaction in movements[:MAX_FORTNIGHT_MOVEMENTS]:
                share = _share(abs(transaction.amount), total)
                lines.append(
                    f"• {_format_short_day(_parse_iso_date(transaction.date))}"
                    f" · {_prettify_description(transaction.description)}"
                    f" {_format_money(transaction.amount, currency, cents=False)}"
                    f" · {_format_percent(share)} · {_humanize_category(transaction.category).lower()}"
                )
            rest = movements[MAX_FORTNIGHT_MOVEMENTS:]
            if rest:
                rest_total = sum(abs(item.amount) for item in rest)
                lines.append(
                    f"• +{len(rest)} movimientos más por"
                    f" {_format_money(rest_total, currency, cents=False)}"
                    f" · {_format_percent(_share(rest_total, total))}"
                )

        # Las cuotas comprometidas no dependen del periodo del informe: se miran
        # todos los planes vigentes, no solo los que tocaron esta quincena.
        commitments = instalment_commitments(load_card_transactions()).get(currency)
        if commitments and commitments["plans"]:
            _append_section_header(
                lines,
                f"📆 CUOTAS YA COMPROMETIDAS · {_format_money(commitments['total'], currency, cents=False)}",
            )
            for plan in commitments["plans"][:MAX_FORTNIGHT_MOVEMENTS]:
                lines.append(
                    f"• {_prettify_description(plan['description'])}"
                    f" {_format_money(plan['remaining_amount'], currency, cents=False)}"
                    f" · quedan {plan['remaining']} de {plan['total_instalments']}"
                    f" × {_format_money(plan['instalment_amount'], currency, cents=False)}"
                )

        if data["excluded"]:
            _append_section_header(lines, "🔁 Internos (no cuentan como gasto)")
            for category, amount in data["excluded"]:
                lines.append(
                    f"• {_humanize_category(category)} {_format_money(amount, currency, cents=False)}"
                )

    for note in notes:
        lines.append("")
        lines.append(f"⚠️ {note}")
    return "\n".join(lines)


def render_fortnight_report_image(
    transactions: Iterable[NormalizedTransaction],
    output_path: Path,
    *,
    today: Optional[date] = None,
    fortnight: Optional[tuple[date, date]] = None,
    previous_transactions: Optional[Iterable[NormalizedTransaction]] = None,
) -> Optional[Path]:
    """PNG del informe quincenal, o `None` si no hay nada que dibujar.

    Arma las filas con los mismos formatos que el mensaje de texto y se las pasa
    al dibujante, para que imagen y texto no puedan mostrar numeros distintos.
    Si Pillow llegara a fallar devuelve `None`: el informe de texto tiene que
    salir igual, una imagen no es motivo para quedarse sin informe.
    """
    start, end = fortnight or fortnight_range(today or date.today())
    breakdown = fortnight_breakdown(transactions, start, end)
    if not breakdown:
        return None

    # Con varias monedas se dibuja la de mayor gasto; el texto las lista a todas.
    currency = max(breakdown, key=lambda item: breakdown[item]["total"])
    data = breakdown[currency]
    total = data["total"]

    previous_total = None
    if previous_transactions is not None:
        previous_start, previous_end = previous_fortnight_range(start)
        previous = fortnight_breakdown(previous_transactions, previous_start, previous_end)
        previous_total = (previous.get(currency) or {}).get("total")

    delta_label = None
    if previous_total:
        delta = _share(total - previous_total, previous_total)
        direction = "más" if delta > 0 else "menos"
        delta_label = (
            f"{_format_percent(abs(delta), decimals=0)} {direction}"
            f" que el {_format_fortnight_range(previous_start, previous_end)}"
            f" ({_format_money(previous_total, currency, cents=False)})"
        )

    refund_label = None
    if data["refunds"]:
        refunded = sum(abs(item.amount) for item in data["refunds"])
        refund_label = (
            f"Incluye {_format_money(refunded, currency, cents=False)} de devoluciones ya descontadas"
        )

    category_rows = [
        (
            _humanize_category(category),
            _format_signed_money(amount, currency, cents=False)
            if amount < 0
            else _format_money(amount, currency, cents=False),
            _format_percent(_share(amount, total)),
            _share(amount, total),
        )
        for category, amount in data["categories"]
    ]
    movement_rows = [
        (
            _format_short_day(_parse_iso_date(transaction.date)),
            _prettify_description(transaction.description),
            _format_money(transaction.amount, currency, cents=False),
            _format_percent(_share(abs(transaction.amount), total)),
        )
        for transaction in data["movements"]
    ]

    # Lo mismo que el texto, para que imagen y mensaje no digan cosas distintas.
    period_transactions = [
        item for item in transactions if start <= _parse_iso_date(item.date) <= end
    ]
    split = split_fixed_variable(period_transactions).get(currency)
    decidable_label = None
    if split and split["total"]:
        decidable_label = (
            f"{_format_money(split['variable'], currency, cents=False)} decidible"
            f" · {_format_percent(split['variable_share'], decimals=0)}"
            f" (fijo {_format_money(split['fixed'], currency, cents=False)})"
        )

    commitments = instalment_commitments(load_card_transactions()).get(currency)
    commitment_title = None
    commitment_rows: list[tuple[str, str]] = []
    if commitments and commitments["plans"]:
        commitment_title = (
            "CUOTAS YA COMPROMETIDAS · "
            f"{_format_money(commitments['total'], currency, cents=False)}"
        )
        commitment_rows = [
            (
                f"{_prettify_description(plan['description'])}"
                f"  ({plan['remaining']} de {plan['total_instalments']})",
                _format_money(plan["remaining_amount"], currency, cents=False),
            )
            for plan in commitments["plans"]
        ]

    try:
        from gastos_app.report_image import render_fortnight_image

        return render_fortnight_image(
            currency=currency,
            data=data,
            start=start,
            end=end,
            period_label=_format_fortnight_range(start, end).capitalize(),
            total_label=_format_money(total, currency, cents=False),
            per_day_label=f"{_format_money(data['per_day'], currency, cents=False)} por día",
            movement_count_label=_format_movement_count(data["movement_count"]),
            delta_label=delta_label,
            refund_label=refund_label,
            decidable_label=decidable_label,
            commitment_title=commitment_title,
            commitment_rows=commitment_rows,
            category_rows=category_rows,
            movement_rows=movement_rows,
            output_path=output_path,
        )
    except Exception as error:  # noqa: BLE001 - Pillow y las fuentes levantan de todo
        print(f"aviso: no pude generar la imagen del informe quincenal: {error}")
        return None


def _pace_alert_lines(
    transactions: Iterable[NormalizedTransaction],
    today: date,
    *,
    currency: str = "UYU",
) -> list[str]:
    """Categorias que van mas rapido que el presupuesto de la quincena en curso."""
    rows = budget_status(transactions, today=today, currency=currency)
    alerts = overspending_alerts(rows)
    if not alerts:
        return []

    start, end = current_period_range(today)
    first = rows[0]
    lines = [
        f"⚠️ RITMO · día {first['elapsed_days']} de {first['span_days']}"
        f" ({_format_fortnight_range(start, end)})"
    ]
    for row in alerts:
        over = row["pace"] - 1
        lines.append(
            f"• {_humanize_category(row['category'])}"
            f" {_format_money(row['spent'], currency, cents=False)}"
            f" de {_format_money(row['budget'], currency, cents=False)}"
            f" · {_format_percent(over, decimals=0)} arriba del ritmo"
            f" · termina en {_format_money(row['projected'], currency, cents=False)}"
        )
    return lines


def build_daily_digest(
    transactions: list[NormalizedTransaction],
    *,
    today: Optional[date] = None,
    requested_date: Optional[str] = None,
    source_path: Optional[Path] = None,
    source_label: Optional[str] = None,
    week_transactions: Optional[list[NormalizedTransaction]] = None,
    week_notes: Iterable[str] = (),
    force_weekly: bool = False,
) -> str:
    target_date, fallback_for = _pick_target_date(transactions, today=today, requested_date=requested_date)
    target_iso = target_date.isoformat()
    base_today = today or date.today()

    day_transactions = [transaction for transaction in transactions if transaction.date == target_iso]
    expenses = [transaction for transaction in day_transactions if _is_reportable_expense(transaction)]
    excluded_expenses = [
        transaction
        for transaction in day_transactions
        if transaction.type == "expense" and transaction.category in EXCLUDED_EXPENSE_CATEGORIES
    ]
    # El pago de la tarjeta figura como credito en el resumen de la tarjeta y
    # un traspaso propio como credito en la cuenta: ninguno es ingreso.
    incomes = [
        transaction
        for transaction in day_transactions
        if transaction.type == "income"
        and not _is_refund(transaction)
        and transaction.category not in EXCLUDED_EXPENSE_CATEGORIES
    ]

    expense_totals, category_totals, refunds = _accumulate_expenses(day_transactions)
    income_totals: dict[str, float] = defaultdict(float)
    net_totals: dict[str, float] = defaultdict(float)
    excluded_category_totals: dict[tuple[str, str], float] = defaultdict(float)
    closing_balances: dict[str, float] = {}

    for transaction in excluded_expenses:
        excluded_category_totals[(transaction.currency, transaction.category)] += abs(transaction.amount)

    for transaction in incomes:
        income_totals[transaction.currency] += transaction.amount

    for transaction in day_transactions:
        net_totals[transaction.currency] += transaction.amount
        balance = _extract_balance(transaction)
        if balance is not None:
            closing_balances[transaction.currency] = balance

    lines = [f"🌅 {_format_day(target_date).capitalize()}"]
    if fallback_for:
        lines.append(
            f"📌 Sin movimientos el {_format_day(_parse_iso_date(fallback_for))}:"
            " te muestro el último día con datos."
        )
    # La fuente habitual es Itaú y repetirlo todos los días es ruido; solo avisamos
    # cuando el mensaje se armó con otra cosa.
    if source_label and source_label != "Itaú":
        lines.append(f"🗂️ Fuente: {source_label}")
    elif source_path and not source_label:
        lines.append(f"🗂️ Fuente: {source_path}")

    lines.append("")
    if expenses:
        for currency, total in sorted(expense_totals.items()):
            count = sum(1 for transaction in expenses if transaction.currency == currency)
            lines.append(
                f"💸 Gastos {_format_money(total, currency, cents=False)} · {_format_movement_count(count)}"
            )
    else:
        lines.append("💸 Sin gastos en el día")

    # Las devoluciones ya vienen restadas del total: se muestran para que el
    # numero de arriba no parezca que salio de la nada.
    refund_totals: dict[str, float] = defaultdict(float)
    for transaction in refunds:
        refund_totals[transaction.currency] += abs(transaction.amount)
    for currency, total in sorted(refund_totals.items()):
        count = sum(1 for transaction in refunds if transaction.currency == currency)
        lines.append(
            f"↩️ Devoluciones {_format_money(total, currency, cents=False)}"
            f" · {_format_movement_count(count)} · ya descontadas"
        )

    for currency, total in sorted(income_totals.items()):
        lines.append(f"💚 Ingresos {_format_money(total, currency, cents=False)}")

    for currency in sorted(set(net_totals) | set(closing_balances)):
        parts = []
        if currency in net_totals:
            parts.append(f"Neto {_format_signed_money(net_totals[currency], currency, cents=False)}")
        if currency in closing_balances:
            parts.append(f"Saldo {_format_money(closing_balances[currency], currency, cents=False)}")
        lines.append(f"📊 {' · '.join(parts)}")

    if category_totals:
        _append_section_header(lines, "🧾 Categorías")
        lines.extend(_category_lines(category_totals))

    if expenses:
        _append_section_header(lines, "🔎 Movimientos")
        lines.extend(_movement_lines(expenses, limit=MAX_DAILY_MOVEMENTS))

    if excluded_category_totals:
        _append_section_header(lines, "🔁 Internos (no cuentan como gasto)")
        lines.extend(_category_lines(excluded_category_totals))

    # Aviso de ritmo: es lo unico del mensaje que mira la quincena EN CURSO en
    # vez de un periodo cerrado. Sirve para llegar antes, no para enterarse
    # despues, asi que sale solo cuando hay algo que avisar.
    alert_lines = _pace_alert_lines(transactions, base_today)
    if alert_lines:
        lines.append("")
        lines.extend(alert_lines)

    if force_weekly or is_weekly_report_day(base_today):
        week_start, week_end = previous_week_range(base_today)
        pool = transactions if week_transactions is None else week_transactions
        lines.append("")
        lines.append(SEPARATOR)
        lines.extend(_build_weekly_section(pool, week_start, week_end, notes=week_notes))

    return "\n".join(lines)


def build_weekly_shared_digest(
    transactions: Iterable[NormalizedTransaction],
    *,
    today: Optional[date] = None,
    week: Optional[tuple[date, date]] = None,
    split_ratio: Optional[float] = None,
    notes: Iterable[str] = (),
) -> Optional[str]:
    """Mensaje reenviable a la pareja con el desglose de supermercado y delivery.

    Devuelve `None` cuando no hubo gastos compartidos: no tiene sentido mandar un
    mensaje pidiendo cero. La excepcion es una semana con datos faltantes, donde el
    cero puede ser falso y hay que decirlo.
    """
    week_start, week_end = week or previous_week_range(today or date.today())
    split = resolve_shared_split(split_ratio)

    # Las devoluciones entran junto con los gastos: si te reintegraron el IVA de
    # una compra de supermercado, a la pareja le tiene que tocar menos.
    shared = [
        transaction
        for transaction in transactions
        if (transaction.type == "expense" or _is_refund(transaction))
        and transaction.category in SHARED_CATEGORIES
        and week_start <= _parse_iso_date(transaction.date) <= week_end
    ]

    header = f"🧾 Gastos compartidos · {_format_week_range(week_start, week_end)}"
    if not shared:
        if not notes:
            return None
        return "\n".join(
            [header, "", "Sin gastos compartidos registrados."]
            + [f"⚠️ {note}" for note in notes]
        )

    currencies = sorted({transaction.currency for transaction in shared})
    lines = [header]

    for currency in currencies:
        currency_shared = [transaction for transaction in shared if transaction.currency == currency]
        if len(currencies) > 1:
            lines.append("")
            lines.append(f"💱 {currency}")

        total = 0.0
        for category in SHARED_CATEGORIES:
            items = sorted(
                [transaction for transaction in currency_shared if transaction.category == category],
                key=lambda item: (item.date, -abs(item.amount)),
            )
            if not items:
                continue

            subtotal = sum(
                -abs(transaction.amount) if _is_refund(transaction) else abs(transaction.amount)
                for transaction in items
            )
            total += subtotal
            icon = SHARED_CATEGORY_ICONS.get(category, "•")
            _append_section_header(
                lines, f"{icon} {_humanize_category(category)} {_format_money(subtotal, currency)}"
            )
            for transaction in items:
                rendered = (
                    _format_signed_money(-abs(transaction.amount), currency)
                    if _is_refund(transaction)
                    else _format_money(transaction.amount, currency)
                )
                lines.append(
                    f"• {_format_short_day(_parse_iso_date(transaction.date))}"
                    f" · {_prettify_description(transaction.description)}"
                    f" {rendered}"
                )

        lines.append("")
        lines.append(SEPARATOR)
        lines.append(f"Total de la semana: {_format_money(total, currency)}")
        lines.append(f"👉 Te toca {_format_share_label(split)}: {_format_money(total * split, currency)}")

    for note in notes:
        lines.append("")
        lines.append(f"⚠️ {note}")
    return "\n".join(lines)


def build_notification_messages(
    transactions: list[NormalizedTransaction],
    *,
    today: Optional[date] = None,
    requested_date: Optional[str] = None,
    source_path: Optional[Path] = None,
    source_label: Optional[str] = None,
    include_shared: bool = True,
    force_weekly: bool = False,
    include_fortnight: bool = True,
    force_fortnight: bool = False,
) -> list[OutgoingMessage]:
    """Mensajes a enviar hoy.

    Siempre el resumen diario; los lunes tambien el de gastos compartidos; y el 1
    y el 16 el informe de la quincena cerrada, con su imagen.
    """
    base_today = today or date.today()
    weekly_day = force_weekly or is_weekly_report_day(base_today)

    week_transactions: Optional[list[NormalizedTransaction]] = None
    week_notes: list[str] = []
    week: Optional[tuple[date, date]] = None
    if weekly_day:
        week = previous_week_range(base_today)
        # Los movimientos del dia vienen de un solo snapshot (mes en curso); la
        # semana puede cruzar de mes y necesita su propia carga.
        week_transactions, week_notes = load_range_transactions(*week)

    messages = [
        OutgoingMessage(
            "daily",
            build_daily_digest(
                transactions,
                today=today,
                requested_date=requested_date,
                source_path=source_path,
                source_label=source_label,
                week_transactions=week_transactions,
                week_notes=week_notes,
                force_weekly=force_weekly,
            ),
        )
    ]

    if weekly_day and include_shared and week is not None:
        shared = build_weekly_shared_digest(
            week_transactions if week_transactions is not None else transactions,
            week=week,
            notes=week_notes,
        )
        if shared:
            messages.append(OutgoingMessage("shared", shared))

    if include_fortnight and (force_fortnight or is_fortnight_report_day(base_today)):
        fortnight_message = build_fortnight_message(base_today)
        if fortnight_message:
            messages.append(fortnight_message)
    return messages


def build_fortnight_message(today: date) -> Optional[OutgoingMessage]:
    """Informe de la quincena cerrada, con su imagen si se pudo dibujar.

    La quincena se carga aparte de los movimientos del dia: el snapshot del dia
    trae solo el mes en curso y la comparacion con la quincena anterior puede
    necesitar el mes pasado.
    """
    fortnight = fortnight_range(today)
    fortnight_transactions, notes = load_range_transactions(*fortnight)
    previous_transactions, _ = load_range_transactions(*previous_fortnight_range(fortnight[0]))

    text = build_fortnight_digest(
        fortnight_transactions,
        fortnight=fortnight,
        previous_transactions=previous_transactions,
        notes=notes,
    )
    if not text:
        return None

    image_path = render_fortnight_report_image(
        fortnight_transactions,
        REPORTS_DIR / f"quincena-{fortnight[0].isoformat()}.png",
        fortnight=fortnight,
        previous_transactions=previous_transactions,
    )
    return OutgoingMessage("fortnight", text, image_path)


def configure_stdout() -> None:
    """La consola de Windows usa cp1252 y los emojis del mensaje la hacen explotar."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    configure_stdout()
    args = _parse_args()
    today = _parse_iso_date(args.today) if args.today else None
    try:
        transactions, source_path, source_label = load_notification_transactions(
            args.source,
            requested_date=args.date,
        )
        messages = build_notification_messages(
            transactions,
            today=today,
            requested_date=args.date,
            source_path=source_path,
            source_label=source_label,
            include_shared=args.only != "daily",
            force_weekly=args.force_weekly,
            force_fortnight=args.force_fortnight,
        )
    except ValueError as error:
        raise SystemExit(str(error)) from None

    selected = [item for item in messages if not args.only or tuple(item)[0] == args.only]
    if not selected:
        raise SystemExit(f"No hay mensaje de tipo '{args.only}' para generar hoy.")

    for index, (_, message) in enumerate(selected):
        if index:
            print(f"\n{SEPARATOR}{SEPARATOR}\n")
        print(message)


if __name__ == "__main__":
    main()
