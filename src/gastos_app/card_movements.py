"""Parseo de la tabla de movimientos actuales de la tarjeta de credito.

Separado del scraper a proposito: la navegacion necesita un navegador y las
credenciales, pero interpretar la tabla es una funcion pura y se puede testear
con HTML de ejemplo. Cuando Itaú cambie la tabla, el ajuste va aca y se verifica
sin volver a entrar al banco.

La tabla no tiene un formato garantizado, asi que nada se toma por posicion: las
columnas se reconocen por su contenido (una fecha parece una fecha, un importe
parece un importe) y las filas crudas se guardan igual para poder rehacer el
parseo sin volver a scrapear.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Iterable, Optional


# "12/08/2026", "12/08/26" y "12-08-2026". El año de dos digitos aparece en la
# vista de movimientos actuales.
DATE_PATTERN = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})$")

# "1/6", "03/12": cuota actual sobre total.
INSTALMENT_PATTERN = re.compile(r"^(\d{1,2})\s*/\s*(\d{1,2})$")

# Itaú marca la moneda en una columna aparte o pegada al importe.
USD_HINTS = ("usd", "u$s", "us$", "dolar", "dólar")
UYU_HINTS = ("uyu", "$", "peso")

# Un importe: 1.234,56 / 1234.56 / -1.234,56 / (1.234,56) para negativos.
AMOUNT_PATTERN = re.compile(r"^\(?-?\s*[\d.,]+\)?$")

CREDIT_HINTS = ("credito", "crédito", "pago", "devolucion", "devolución", "abono")


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def parse_table_date(value: str, *, today: Optional[date] = None) -> Optional[str]:
    """Fecha de la tabla a ISO, o `None` si la celda no es una fecha."""
    match = DATE_PATTERN.match(_clean(value))
    if match is None:
        return None

    day, month, year = (int(part) for part in match.groups())
    if year < 100:
        # Ventana movil sobre el siglo actual: el resumen nunca muestra fechas
        # lejanas, asi que el siglo del año en curso siempre es el correcto.
        century = (today or date.today()).year // 100 * 100
        year += century
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_amount(value: str) -> Optional[float]:
    """Importe de la tabla a float. Devuelve `None` si la celda no es un numero.

    Itaú usa coma decimal y punto de miles, y a veces encierra los negativos en
    parentesis en vez de ponerles signo.
    """
    text = _clean(value)
    if not text:
        return None

    for hint in ("USD", "UYU", "U$S", "US$", "$"):
        text = text.replace(hint, "")
    text = text.replace(" ", "")
    if not text or not AMOUNT_PATTERN.match(text):
        return None

    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    if text.startswith("-"):
        negative = True
        text = text[1:]

    if "," in text:
        # Con coma presente ella es el decimal y los puntos son miles.
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    elif "." in text:
        # Un solo punto y sin coma es ambiguo: "42.109" son cuarenta y dos mil
        # en formato uruguayo, pero "120.50" son ciento veinte con cincuenta. Lo
        # decide la cantidad de digitos que siguen: tres es separador de miles.
        _, _, decimals = text.partition(".")
        if len(decimals) == 3:
            text = text.replace(".", "")

    try:
        amount = float(text)
    except ValueError:
        return None
    return -amount if negative else amount


def parse_instalment(value: str) -> Optional[tuple[int, int]]:
    match = INSTALMENT_PATTERN.match(_clean(value))
    if match is None:
        return None
    current, total = int(match.group(1)), int(match.group(2))
    if total < 1 or current < 1 or current > total:
        return None
    return current, total


def detect_currency(cells: Iterable[str], *, default: str = "UYU") -> str:
    for cell in cells:
        lowered = _clean(cell).lower()
        if any(hint in lowered for hint in USD_HINTS):
            return "USD"
    return default


def _looks_like_header(cells: list[str]) -> bool:
    joined = " ".join(cells).lower()
    if not joined.strip():
        return False
    has_date = any(parse_table_date(cell) for cell in cells)
    return not has_date and ("fecha" in joined or "concepto" in joined or "importe" in joined)


def parse_card_rows(
    rows: Iterable[Iterable[Any]],
    *,
    today: Optional[date] = None,
    default_currency: str = "UYU",
) -> list[dict[str, Any]]:
    """Filas crudas de la tabla a movimientos.

    Descarta encabezados, subtotales y cualquier fila sin fecha o sin importe: la
    tabla mezcla filas de datos con filas de "Total" y de seccion por moneda.
    Una seccion en dolares cambia la moneda de las filas que le siguen.
    """
    movements: list[dict[str, Any]] = []
    current_currency = default_currency

    for raw_row in rows:
        cells = [_clean(cell) for cell in raw_row]
        if not any(cells) or _looks_like_header(cells):
            # Un encabezado de seccion puede ser el que anuncia la moneda.
            if cells and detect_currency(cells, default="") == "USD":
                current_currency = "USD"
            continue

        iso_date = next((parsed for cell in cells if (parsed := parse_table_date(cell, today=today))), None)
        if iso_date is None:
            # Fila sin fecha: puede ser el titulo de la seccion en dolares.
            detected = detect_currency(cells, default="")
            if detected:
                current_currency = detected
            continue

        instalment = next((parsed for cell in cells if (parsed := parse_instalment(cell))), None)

        # El importe se busca de derecha a izquierda: la ultima columna numerica es
        # el importe del movimiento, y las de la izquierda suelen ser codigos.
        amount = None
        for cell in reversed(cells):
            if parse_instalment(cell) is not None or parse_table_date(cell, today=today) is not None:
                continue
            amount = parse_amount(cell)
            if amount is not None:
                break
        if amount is None:
            continue

        description = _pick_description(cells, today=today)
        if not description:
            continue

        row_currency = detect_currency(cells, default=current_currency)
        # En la tarjeta un consumo es un gasto, asi que el signo se fuerza:
        # la tabla muestra los importes en positivo salvo los credidos.
        is_credit = any(hint in description.lower() for hint in CREDIT_HINTS) or amount < 0
        signed = abs(amount) if is_credit else -abs(amount)

        movement: dict[str, Any] = {
            "date": iso_date,
            "description": description,
            "amount": signed,
            "currency": row_currency,
            "type": "income" if is_credit else "expense",
            "raw_row": cells,
        }
        if instalment:
            movement["instalment"] = {"current": instalment[0], "total": instalment[1]}
        movements.append(movement)

    return movements


# Itaú nombra la moneda en palabras en el payload de la tarjeta.
CURRENCY_NAMES = {
    "pesos": "UYU",
    "peso": "UYU",
    "dolares": "USD",
    "dólares": "USD",
    "dolar": "USD",
    "dólar": "USD",
}


def normalize_currency_name(value: Any) -> str:
    text = _clean(value).lower()
    for name, code in CURRENCY_NAMES.items():
        if name in text:
            return code
    return "UYU"


def _payload_date(value: Any) -> Optional[str]:
    """La fecha del payload viene como objeto Joda o como texto."""
    if isinstance(value, str):
        return parse_table_date(value) or (value if len(value) == 10 and value[4] == "-" else None)
    if not isinstance(value, dict):
        return None
    year, month, day = value.get("year"), value.get("monthOfYear"), value.get("dayOfMonth")
    if not all(isinstance(part, int) for part in (year, month, day)):
        return None
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_card_movements(payload: Any) -> list[dict[str, Any]]:
    """Movimientos crudos del payload de `movimientos_actuales`."""
    if not isinstance(payload, dict):
        return []
    movements = (
        payload.get("itaulink_msg", {})
        .get("data", {})
        .get("datos", {})
        .get("datosMovimientos", {})
        .get("movimientos")
    )
    if isinstance(movements, list):
        return [item for item in movements if isinstance(item, dict)]
    return []


def parse_card_payload(payload: Any) -> list[dict[str, Any]]:
    """Payload del endpoint de la tarjeta a movimientos normalizados.

    Se prefiere al parseo de la tabla: el JSON trae la fecha ya desarmada, la
    moneda y las cuotas en campos propios, sin depender del HTML.

    El signo se invierte respecto del extracto: ahi un consumo figura en
    positivo y los credidos en negativo, y en el resto de la app un gasto es
    negativo.
    """
    parsed: list[dict[str, Any]] = []
    for item in extract_card_movements(payload):
        iso_date = _payload_date(item.get("fecha"))
        description = _clean(item.get("nombreComercio"))
        raw_amount = item.get("importe")
        if iso_date is None or not description or not isinstance(raw_amount, (int, float)):
            continue

        amount = -float(raw_amount)
        movement: dict[str, Any] = {
            "date": iso_date,
            "description": description,
            "amount": amount,
            "currency": normalize_currency_name(item.get("moneda")),
            "type": "expense" if amount < 0 else "income",
            "raw_row": [],
        }

        current, total = item.get("nroCuota"), item.get("cantCuotas")
        if isinstance(current, int) and isinstance(total, int) and total > 1:
            movement["instalment"] = {"current": current, "total": total}
        if _clean(item.get("tipo")):
            movement["card_movement_type"] = _clean(item.get("tipo"))
        parsed.append(movement)
    return parsed


def _pick_description(cells: list[str], *, today: Optional[date] = None) -> str:
    """La celda mas larga que no sea fecha, importe ni cuota."""
    candidates = [
        cell
        for cell in cells
        if cell
        and parse_table_date(cell, today=today) is None
        and parse_instalment(cell) is None
        and parse_amount(cell) is None
    ]
    if not candidates:
        return ""
    return max(candidates, key=len)
