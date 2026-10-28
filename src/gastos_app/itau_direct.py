"""Pedidos directos a itaulink con la sesion del navegador ya logueado.

El login y el inicio seguro siguen en el navegador: el formulario lleva datos que
arma el JS de Itau (huella del dispositivo, sesion antifraude) y el SMS lo exige
el servidor. Una vez adentro, los movimientos se piden con los mismos POST que
hace la pagina, sin recorrer pantallas: cada click era un punto mas donde un
cambio de Itau o un modal tumbaba la corrida.

`page.request` comparte las cookies del contexto, asi que la sesion viaja sola.
Los headers propios de los XHR de Itau (CSRF) se copian de los que la pagina
manda por su cuenta apenas carga la home.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urljoin

XHR_HEADER_NAMES = ("x-csrf-token", "x-requested-with")
FORM_CONTENT_TYPE = "application/x-www-form-urlencoded; charset=UTF-8"
JSON_ACCEPT = "application/json, text/javascript, */*; q=0.01"
ITAULINK_TRX = "itaulink.com.uy/trx/"

# El cuerpo que manda la pagina al pedir el mes actual: indice, moneda y el id de
# la cuenta (el ultimo tramo del href).
ACCOUNT_MOVEMENTS_SUFFIX = "/mesActual"
ACCOUNT_MOVEMENTS_BODY = "0:URGP:{account_id}"

CARD_MOVEMENTS_MARKER = "/movimientos_actuales"
CARD_REFRESH_SUFFIX = "/actualizar"

HEADERS_WAIT_MS = 10000
HEADERS_POLL_MS = 250


class XhrHeaderRecorder:
    """Guarda los headers de XHR que la pagina manda a itaulink por su cuenta."""

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}

    def __call__(self, request: Any) -> None:
        if request.resource_type not in ("xhr", "fetch") or ITAULINK_TRX not in request.url:
            return
        for name in XHR_HEADER_NAMES:
            value = request.headers.get(name)
            if value:
                self.headers[name] = value

    def wait(self, page: Any, *, timeout_ms: int = HEADERS_WAIT_MS) -> dict[str, str]:
        """Espera el CSRF; si no aparece se sigue igual y decide el servidor."""
        elapsed = 0
        while "x-csrf-token" not in self.headers and elapsed < timeout_ms:
            page.wait_for_timeout(HEADERS_POLL_MS)
            elapsed += HEADERS_POLL_MS
        if "x-csrf-token" not in self.headers:
            print("aviso: no vi el x-csrf-token en los XHR de Itau; pruebo los pedidos sin el.")
        return dict(self.headers)


def post_json(
    page: Any, path: str, body: str, headers: dict[str, str], *, timeout_ms: int
) -> Optional[Any]:
    url = urljoin(page.url, path)
    try:
        response = page.request.post(
            url,
            data=body,
            headers={
                "content-type": FORM_CONTENT_TYPE,
                "accept": JSON_ACCEPT,
                "x-requested-with": "XMLHttpRequest",
                **headers,
            },
            timeout=timeout_ms,
        )
    except Exception as error:  # noqa: BLE001 - Playwright levanta de todo
        print(f"Pedido directo a {path} fallo: {error}")
        return None
    if not response.ok:
        print(f"Pedido directo a {path} respondio {response.status}.")
        return None
    try:
        return response.json()
    except (ValueError, json.JSONDecodeError, Exception):  # noqa: BLE001
        print(f"Pedido directo a {path} no devolvio JSON (puede haber vencido la sesion).")
        return None


def account_movements_request(account_href: str) -> tuple[str, str]:
    base = account_href.rstrip("/")
    account_id = base.rsplit("/", 1)[-1]
    return base + ACCOUNT_MOVEMENTS_SUFFIX, ACCOUNT_MOVEMENTS_BODY.format(account_id=account_id)


def fetch_account_movements(
    page: Any,
    account_href: str,
    headers: dict[str, str],
    *,
    timeout_ms: int,
    accept: Callable[[Any], Optional[Any]],
) -> tuple[Optional[Any], str]:
    path, body = account_movements_request(account_href)
    payload = post_json(page, path, body, headers, timeout_ms=timeout_ms)
    return (accept(payload) if payload is not None else None), urljoin(page.url, path)


def latest_card_endpoint(output_dir: Path) -> Optional[str]:
    """El endpoint de movimientos que dejo la ultima corrida que llego a la tarjeta.

    El id de la tarjeta viaja en la URL y no cambia entre corridas; sacarlo de
    ahi evita recorrer las pantallas de la tarjeta solo para averiguarlo.
    """
    for path in sorted(output_dir.glob("tarjeta-*.json"), reverse=True):
        try:
            endpoint = json.loads(path.read_text(encoding="utf-8")).get("endpoint")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(endpoint, str) and CARD_MOVEMENTS_MARKER in endpoint:
            return endpoint
    return None


def fetch_card_payload(
    page: Any,
    endpoint: str,
    headers: dict[str, str],
    *,
    timeout_ms: int,
    accept: Callable[[Any], Any],
) -> Optional[Any]:
    # La pagina "actualiza" la tarjeta antes de pedir los movimientos; se repite
    # el mismo paso por si el servidor arma ahi el estado que despues lee.
    card_base = endpoint.split(CARD_MOVEMENTS_MARKER, 1)[0]
    card_id = card_base.rsplit("/", 1)[-1]
    post_json(page, card_base + CARD_REFRESH_SUFFIX, card_id, headers, timeout_ms=timeout_ms)

    payload = post_json(page, endpoint, "{}", headers, timeout_ms=timeout_ms)
    if payload is None or not accept(payload):
        return None
    return payload
