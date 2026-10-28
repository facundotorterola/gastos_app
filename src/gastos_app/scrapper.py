from __future__ import annotations

import argparse
from datetime import datetime
import os
import re
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Optional
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Request
from playwright.sync_api import Response
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from gastos_app.card_movements import (
    extract_card_movements,
    parse_card_payload,
    parse_card_rows,
)
from gastos_app.config import ROOT_DIR
from gastos_app.itau_api import DEFAULT_ENV_FILE, load_env_file
from gastos_app.itau_direct import (
    XhrHeaderRecorder,
    fetch_account_movements,
    fetch_card_payload,
    latest_card_endpoint,
)
from gastos_app.storage import write_json
from gastos_app.token_prompt import telegram_token_prompt_from_env


DEFAULT_URL = "https://www.itau.com.uy/inst/"
LOGIN_URL_HINTS = ("login", "auth", "token", "session", "procesar", "documento")
DEFAULT_OUTPUT_DIR = ROOT_DIR / "src" / "notifier" / "data"

# Perfil de Chrome que sobrevive entre corridas. Desde el 16/10/2026 Itau pide
# iToken o SMS ("inicio seguro") a los dispositivos que no reconoce, y un
# navegador nuevo por corrida es un dispositivo nuevo cada dia. Con el perfil
# guardado el token se ingresa una vez y las cookies del dispositivo quedan.
BROWSER_PROFILE_DIR = ROOT_DIR / ".browser-profile" / "chrome"

# Google Chrome instalado en vez del Chromium que trae Playwright: en el Chrome
# de todos los dias Itau no pide el token, y el Chromium con perfil persistente
# lo siguio pidiendo. Si Chrome no esta instalado se cae al Chromium.
DEFAULT_BROWSER_CHANNEL = "chrome"

SECURE_LOGIN_PATH = "/trx/inicio-seguro"
DEFAULT_SECURE_LOGIN_WAIT_MS = 5 * 60 * 1000
# El link del mes actual aparece visible antes de que el JS que dispara el XHR
# quede bindeado; sin esta espera el click no produce ninguna request.
DEFAULT_SETTLE_MS = 2500
DEFAULT_MES_ACTUAL_ATTEMPTS = 3
DEFAULT_LOGIN_ATTEMPTS = 3
# Despues del login exitoso Itau redirige de itau.com.uy a itaulink.com.uy; si la
# URL no cambia de host el submit no salio, por mas que el click se haya hecho.
LOGGED_IN_URL_HINT = "itaulink.com.uy"
# Itau muestra a veces un modal promocional despues del login. Como no aparece
# siempre, esperarlo en el flujo normal seria pagar un timeout en cada corrida:
# lo tratamos como un estorbo que se cierra solo cuando aparece y tapa algo.
# El `:visible` no es opcional: la home tiene cuatro `.modal-content` en el DOM
# (datos personales, perfil inversor, estado de cuenta y el promocional) y casi
# todos estan ocultos. Sin filtrar, el locator agarra el primero, que nunca es el
# que esta tapando, y el modal real pasa desapercibido.
PROMO_MODAL_SELECTOR = ".modal-content:visible"
# Lo que realmente bloquea el click es el backdrop a pantalla completa, y con
# data-backdrop="static" no se cierra clickeandolo. Puede quedar colgado sin su
# modal si el cierre salio a medias, asi que tambien cuenta como estorbo.
PROMO_MODAL_BACKDROP_SELECTOR = ".modal-backdrop:visible"
# El onclick vive en el span, no en el button que lo contiene:
#   <button class="close" data-dismiss="modal"><span onclick="closeModal...()">X</span></button>
# Clickear el button puede no disparar nada, asi que va primero el span.
# Ojo: no agregar un `[data-dismiss=modal]` generico. En este modal tambien lo tiene
# el link "No volver a mostrar", que llama a noVolverAMostrarBannerTracking() y
# desactiva el banner en la cuenta para siempre.
PROMO_MODAL_CLOSE_SELECTORS = (
    ".modal-content:visible button.close:visible span:visible",
    ".modal-content:visible .close:visible",
)
# Cerrar el modal no puede comerse el presupuesto de la accion que estaba tapando.
DEFAULT_MODAL_CLOSE_TIMEOUT_MS = 5000
# Bootstrap saca el modal con un fade, asi que recien despues de la animacion se
# puede saber si el click sirvio.
MODAL_CLOSE_POLL_MS = 300
MODAL_CLOSE_POLLS = 5
# Trackers de la home de Itau que no aportan nada al scraping y pueden demorar
# el domcontentloaded mas alla del timeout; los cortamos antes de que salgan.
BLOCKED_HOSTS = (
    "googletagmanager.com",
    "google-analytics.com",
    "googleadservices.com",
    "googleads.g.doubleclick.net",
    "ad.doubleclick.net",
    "analytics.tiktok.com",
    "analytics-ipv6.tiktokw.us",
    "we-stats.com",
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Abre el sitio de Itau, completa el documento y presiona el boton procesar."
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Archivo .env a cargar antes de leer variables de entorno.",
    )
    parser.add_argument(
        "--documento",
        default=os.environ.get("ITAU_DOCUMENTO"),
        help="Valor para cargar en el input con id 'documento'. Tambien puede venir de ITAU_DOCUMENTO.",
    )
    parser.add_argument(
        "--password",
        default=os.environ.get("ITAU_PASSWORD"),
        help="Valor para cargar en el input con id 'pass'. Tambien puede venir de ITAU_PASSWORD.",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help="URL objetivo a automatizar.",
    )
    parser.add_argument(
        "--account-href",
        default=os.environ.get("ITAU_ACCOUNT_HREF"),
        help="Href exacto del link a clickear despues de entrar en cajas de ahorro.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directorio donde guardar el JSON de movimientos del mes actual.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Ejecuta el navegador sin interfaz grafica.",
    )
    parser.add_argument(
        "--wait-ms",
        type=int,
        default=60000,
        help="Tiempo de espera luego del click para inspeccion manual o carga posterior.",
    )
    parser.add_argument(
        "--settle-ms",
        type=int,
        default=DEFAULT_SETTLE_MS,
        help="Espera entre que el link del mes actual se vuelve visible y el click, para que el JS quede bindeado.",
    )
    parser.add_argument(
        "--mes-actual-attempts",
        type=int,
        default=DEFAULT_MES_ACTUAL_ATTEMPTS,
        help="Cantidad de clicks a reintentar sobre a#linkMesActual hasta capturar el JSON.",
    )
    parser.add_argument(
        "--card",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Lee tambien los movimientos de la tarjeta de credito. Usa --no-card para saltearlo.",
    )
    parser.add_argument(
        "--login-attempts",
        type=int,
        default=DEFAULT_LOGIN_ATTEMPTS,
        help="Cantidad de submits a reintentar en el login hasta que Itau redirija a itaulink.",
    )
    return parser.parse_args()


BLOCKED_PATHS = ("/ccm/collect", "/rmkt/collect", "/pagead/viewthroughconversion")

# La home de itaulink. Los pasos de la tarjeta arrancan desde ahi: cuando se
# capturaron los movimientos de la cuenta el navegador quedo dentro del estado de
# cuenta, donde `#tarjetasCredito` no existe. Se vuelve por URL y no buscando un
# boton de inicio porque es deterministico y la sesion ya esta en las cookies.
HOME_PATH = "/trx/"

# Ruta hasta la pantalla de la tarjeta, ya desde la home.
CREDIT_CARD_STEPS = (
    ("#tarjetasCredito", "tarjetas de credito"),
    ("#verMasTarjetaCredito", "ver mas de la tarjeta"),
)

# Y desde ahi, la parte que no es obvia. El link que pide los movimientos existe
# en el HTML pero llega inerte: sin `onclick` ni `data-action`. Los recibe cuando
# el panel "ver todas" se recarga por AJAX, y ese panel se abre con este div.
CREDIT_CARD_MORE_PANEL_SELECTOR = "#headingOne"

# El link ya inicializado. Nunca es visible, asi que un click de Playwright falla
# por mas que el elemento este listo: se dispara por JS, que ignora visibilidad.
CREDIT_CARD_MOVEMENTS_LINK_ID = "movimientosActuales"

# Trozo de la URL del endpoint que devuelve los movimientos.
CREDIT_CARD_ENDPOINT_HINT = "movimientos_actuales"

CREDIT_CARD_TABLE_SELECTOR = "#tbl_movimientos_actuales"

# Cuanto esperar a que el panel inyecte el `data-action` en el link.
CREDIT_CARD_ACTION_POLL_MS = 1000
CREDIT_CARD_ACTION_POLLS = 20

# Lee el `data-action` que el AJAX del panel deja en el link. Mientras sea `null`
# el link todavia no sirve para nada.
CREDIT_CARD_ACTION_SCRIPT = """
(id) => {
  const el = document.getElementById(id);
  return el ? el.getAttribute('data-action') : null;
}
"""

CREDIT_CARD_CLICK_SCRIPT = """
(id) => {
  const el = document.getElementById(id);
  if (!el) return false;
  el.click();
  return true;
}
"""

# La tabla se llena por JS despues de que aparece el contenedor, asi que hay que
# esperar a que tenga filas y no solo a que exista.
CREDIT_CARD_ROWS_POLL_MS = 500
CREDIT_CARD_ROWS_POLLS = 20

# Lee la tabla completa, encabezados incluidos, sin interpretar nada: la
# interpretacion vive en `card_movements` y se testea sin navegador.
CREDIT_CARD_TABLE_SCRIPT = """
(selector) => {
  const table = document.querySelector(selector);
  if (!table) return null;
  return [...table.querySelectorAll('tr')].map(
    (tr) => [...tr.querySelectorAll('th,td')].map((cell) => (cell.innerText || '').trim())
  );
}
"""


def _block_trackers(route: Any) -> None:
    url = route.request.url.lower()
    if any(host in url for host in BLOCKED_HOSTS) or any(path in url for path in BLOCKED_PATHS):
        route.abort()
        return
    route.continue_()


# Campos del form de login que no pueden quedar en daily.log: la clave y el
# documento viajan en texto plano en el POST a /trx/doLogin.
SENSITIVE_PAYLOAD_KEY = re.compile(
    r"pass|pwd|documento|usuario|username|empresa|bfp|token", re.IGNORECASE
)


def _redact_payload(post_data: str) -> str:
    if "=" not in post_data or post_data.lstrip().startswith(("{", "[")):
        return post_data
    pairs = parse_qsl(post_data, keep_blank_values=True)
    if not pairs:
        return post_data
    return "&".join(
        f"{key}=***" if value and SENSITIVE_PAYLOAD_KEY.search(key) else f"{key}={value}"
        for key, value in pairs
    )


def _log_request(request: Request) -> None:
    url = request.url.lower()
    if request.method == "POST" or any(hint in url for hint in LOGIN_URL_HINTS):
        print(f">>> {request.method} {request.url}")
        if request.post_data:
            print(f"    payload: {_redact_payload(request.post_data)}")


def _log_response(response: Response) -> None:
    url = response.url.lower()
    if any(hint in url for hint in LOGIN_URL_HINTS):
        print(f"<<< {response.status} {response.url}")


def _extract_movimientos_payload(payload: Any) -> Optional[Any]:
    if not isinstance(payload, dict):
        return None

    data = payload.get("itaulink_msg", {}).get("data", {})
    if "movimientosMesActual" in data:
        return payload
    if "movimientosMesActual" in payload:
        return payload
    return None


def _save_payload(payload: Any, output_dir: Path) -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d")
    output_path = output_dir / f"data-{timestamp}.json"
    write_json(output_path, payload)
    return output_path


def _is_visible(page: Any, selector: str) -> bool:
    """`is_visible` sin espera: un chequeo caro aca se paga en cada corrida."""
    try:
        return bool(page.locator(selector).first.is_visible())
    except Exception:  # noqa: BLE001 - un selector roto no puede tumbar el scraping
        return False


def _modal_is_blocking(page: Any) -> bool:
    return _is_visible(page, PROMO_MODAL_SELECTOR) or _is_visible(page, PROMO_MODAL_BACKDROP_SELECTOR)


def _wait_until_modal_is_gone(page: Any) -> bool:
    """True si el modal se fue. Espera el fade antes de dar el click por fallido."""
    for _ in range(MODAL_CLOSE_POLLS):
        if not _modal_is_blocking(page):
            return True
        page.wait_for_timeout(MODAL_CLOSE_POLL_MS)
    return not _modal_is_blocking(page)


def _close_promo_modal(page: Any, *, timeout_ms: int = DEFAULT_MODAL_CLOSE_TIMEOUT_MS) -> bool:
    """Cierra el modal promocional si esta tapando. Devuelve True si cerro algo.

    Verifica despues de cada click en vez de confiar en que salio: el caso comun no
    es que el click falle, es que se haga sobre el elemento equivocado y no dispare
    nada.
    """
    if not _modal_is_blocking(page):
        return False

    for selector in PROMO_MODAL_CLOSE_SELECTORS:
        if not _is_visible(page, selector):
            continue
        try:
            page.locator(selector).first.click(timeout=timeout_ms)
        except Exception:  # noqa: BLE001 - probamos el siguiente candidato
            continue
        if not _wait_until_modal_is_gone(page):
            continue
        print(f"Modal promocional cerrado con {selector}.")
        return True

    # Si el markup del boton cambio, Escape suele alcanzar igual.
    try:
        page.keyboard.press("Escape")
    except Exception:  # noqa: BLE001
        pass
    if _wait_until_modal_is_gone(page):
        print("Modal promocional cerrado con Escape.")
        return True

    print("Detecte el modal promocional pero no pude cerrarlo.")
    return False


def _register_promo_modal_handler(page: Any) -> bool:
    """Deja que Playwright cierre el modal justo antes de la accion que estaria tapando.

    Es mejor que chequear el modal a mano en cada paso: el handler corre solo cuando
    el modal esta visible, asi que el flujo normal no paga ninguna espera extra.
    """

    def _handle(*_args: Any) -> None:
        _close_promo_modal(page)

    try:
        page.add_locator_handler(
            page.locator(PROMO_MODAL_SELECTOR).first,
            _handle,
            # Sin esto Playwright exige que el modal desaparezca y levanta si quedo
            # colgado; preferimos seguir y que el reintento de la accion decida.
            no_wait_after=True,
        )
    except Exception as error:  # noqa: BLE001 - seguimos con el fallback manual
        print(f"No pude registrar el handler del modal promocional: {error}")
        return False
    return True


def _click_once(page: Any, selector: str, *, wait_ms: int, settle_ms: int) -> None:
    page.locator(selector).wait_for(state="visible", timeout=wait_ms)
    if settle_ms > 0:
        page.wait_for_timeout(settle_ms)
    # Chequear antes de clickear no cuesta nada: `:visible` no espera, asi que sin
    # modal son milisegundos. Y evita el caso caro, que es descubrirlo recien cuando
    # el click ya quemo todo el timeout contra el backdrop. Va despues del settle
    # para darle al modal tiempo de aparecer.
    _close_promo_modal(page)
    page.locator(selector).click()


def _click_when_visible(
    page: Any,
    selector: str,
    *,
    wait_ms: int,
    success_message: str,
    failure_message: str,
    settle_ms: int = 0,
) -> bool:
    try:
        _click_once(page, selector, wait_ms=wait_ms, settle_ms=settle_ms)
    except PlaywrightTimeoutError:
        # Red de seguridad del handler: el modal puede haber aparecido despues del
        # chequeo, o con un markup que no reconocimos. Solo reintentamos si habia
        # algo tapando, para no duplicar la espera cuando el problema es otro.
        if not _close_promo_modal(page):
            print(failure_message)
            return False
        try:
            _click_once(page, selector, wait_ms=wait_ms, settle_ms=settle_ms)
        except PlaywrightTimeoutError:
            print(failure_message)
            return False

    print(success_message)
    return True


def _go_home(page: Any, *, wait_ms: int) -> bool:
    """Vuelve a la home de itaulink conservando la sesion."""
    split = urlsplit(page.url)
    if not split.netloc:
        print(f"No pude deducir la home desde {page.url!r}.")
        return False

    home_url = f"{split.scheme}://{split.netloc}{HOME_PATH}"
    try:
        page.goto(home_url, wait_until="domcontentloaded", timeout=wait_ms)
    except PlaywrightTimeoutError:
        print(f"No pude volver a {home_url} dentro del tiempo de espera.")
        return False

    print(f"De vuelta en la home: {page.url}")
    # Volver a la home puede traer de nuevo el modal promocional.
    _close_promo_modal(page)
    return True


def _read_credit_card_rows(page: Any, *, wait_ms: int) -> Optional[list[list[str]]]:
    """Filas crudas de `#tbl_movimientos_actuales`, o `None` si no cargo."""
    try:
        page.locator(CREDIT_CARD_TABLE_SELECTOR).first.wait_for(state="visible", timeout=wait_ms)
    except PlaywrightTimeoutError:
        print(f"No aparecio {CREDIT_CARD_TABLE_SELECTOR} dentro del tiempo de espera.")
        return None

    # Con la tabla visible pero vacia el parseo devolveria cero movimientos y
    # pareceria que no hubo consumos, que es peor que avisar que no cargo.
    for _ in range(CREDIT_CARD_ROWS_POLLS):
        rows = page.evaluate(CREDIT_CARD_TABLE_SCRIPT, CREDIT_CARD_TABLE_SELECTOR)
        if rows and any(any(cell for cell in row) for row in rows):
            return rows
        page.wait_for_timeout(CREDIT_CARD_ROWS_POLL_MS)

    print(f"{CREDIT_CARD_TABLE_SELECTOR} quedo sin filas; no hay movimientos que leer.")
    return None


def _wait_for_movements_action(page: Any) -> Optional[str]:
    """Espera a que el panel "ver todas" inyecte el `data-action` en el link."""
    for _ in range(CREDIT_CARD_ACTION_POLLS):
        try:
            action = page.evaluate(CREDIT_CARD_ACTION_SCRIPT, CREDIT_CARD_MOVEMENTS_LINK_ID)
        except Exception:  # noqa: BLE001 - la pagina puede estar recargandose
            action = None
        if action:
            return str(action)
        page.wait_for_timeout(CREDIT_CARD_ACTION_POLL_MS)
    return None


def _card_json_result(payload: Any, endpoint: str) -> dict[str, Any]:
    movements = parse_card_payload(payload)
    print(f"Tarjeta: {len(movements)} movimientos leidos del JSON.")
    return {
        "source": "itau_tarjeta_movimientos_actuales",
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
        "endpoint": endpoint,
        # El payload crudo queda guardado para rehacer el parseo sin
        # volver a entrar al banco.
        "payload": payload,
        "movements": movements,
    }


def _fetch_card_direct(
    page: Any, output_dir: Path, headers: dict[str, str], *, timeout_ms: int
) -> Optional[dict[str, Any]]:
    endpoint = latest_card_endpoint(output_dir)
    if endpoint is None:
        print("Sin endpoint de tarjeta de una corrida anterior; recorro las pantallas.")
        return None
    payload = fetch_card_payload(
        page, endpoint, headers, timeout_ms=timeout_ms, accept=extract_card_movements
    )
    if payload is None:
        print("El pedido directo de la tarjeta no trajo movimientos; recorro las pantallas.")
        return None
    print(f"JSON de movimientos de tarjeta pedido directo a {endpoint}")
    return _card_json_result(payload, endpoint)


def scrape_credit_card(page: Any, *, wait_ms: int, settle_ms: int) -> Optional[dict[str, Any]]:
    """Navega hasta los movimientos de la tarjeta y devuelve el payload.

    Se queda con el JSON del endpoint en vez de la tabla del modal: trae la fecha
    desarmada, la moneda y las cuotas en campos propios, y no depende del HTML.
    La tabla queda como respaldo por si el JSON no aparece.

    Devuelve `None` ante cualquier paso que falle. El llamador tiene que seguir
    igual: los movimientos de la cuenta ya estan capturados y perderlos por un
    problema en la tarjeta seria cambiar un hueco por otro mas grande.
    """
    captured: dict[str, Any] = {"payload": None}

    def _capture(response: Response) -> None:
        if CREDIT_CARD_ENDPOINT_HINT not in response.url:
            return
        try:
            payload = response.json()
        except Exception:  # noqa: BLE001 - la respuesta puede no ser JSON
            return
        if extract_card_movements(payload):
            captured["payload"] = payload
            print(f"JSON de movimientos de tarjeta detectado en {response.url}")

    page.on("response", _capture)
    try:
        if not _go_home(page, wait_ms=wait_ms):
            return None

        for selector, label in CREDIT_CARD_STEPS:
            clicked = _click_when_visible(
                page,
                selector,
                wait_ms=wait_ms,
                settle_ms=settle_ms,
                success_message=f"Click realizado en {selector} ({label}).",
                failure_message=f"No aparecio {selector} ({label}) dentro del tiempo de espera.",
            )
            if not clicked:
                return None

        # Abrir "ver todas" no es opcional ni cosmetico: es lo que hace que el
        # link de movimientos reciba su `data-action` y deje de ser inerte.
        if not _click_when_visible(
            page,
            CREDIT_CARD_MORE_PANEL_SELECTOR,
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            success_message=f"Panel de funcionalidades abierto ({CREDIT_CARD_MORE_PANEL_SELECTOR}).",
            failure_message=f"No aparecio {CREDIT_CARD_MORE_PANEL_SELECTOR} dentro del tiempo de espera.",
        ):
            return None

        action = _wait_for_movements_action(page)
        if action is None:
            print(f"#{CREDIT_CARD_MOVEMENTS_LINK_ID} nunca recibio su data-action.")
            return None
        print(f"Endpoint de movimientos de tarjeta: {action}")

        if not page.evaluate(CREDIT_CARD_CLICK_SCRIPT, CREDIT_CARD_MOVEMENTS_LINK_ID):
            print(f"No encontre #{CREDIT_CARD_MOVEMENTS_LINK_ID} para disparar el pedido.")
            return None

        rows: Optional[list[list[str]]] = None
        for _ in range(CREDIT_CARD_ROWS_POLLS):
            if captured["payload"] is not None:
                break
            page.wait_for_timeout(CREDIT_CARD_ROWS_POLL_MS)
        else:
            # Sin JSON probamos la tabla, que para entonces ya deberia estar.
            rows = _read_credit_card_rows(page, wait_ms=wait_ms)

        if captured["payload"] is not None:
            return _card_json_result(captured["payload"], action)

        if rows:
            movements = parse_card_rows(rows)
            print(f"Tarjeta: {len(movements)} movimientos leidos de la tabla (sin JSON).")
            return {
                "source": "itau_tarjeta_movimientos_actuales",
                "scraped_at": datetime.now().isoformat(timespec="seconds"),
                "endpoint": action,
                "table_selector": CREDIT_CARD_TABLE_SELECTOR,
                "rows": rows,
                "movements": movements,
            }

        print("No pude obtener los movimientos de la tarjeta ni por JSON ni por la tabla.")
        return None
    finally:
        try:
            page.remove_listener("response", _capture)
        except Exception:  # noqa: BLE001 - no vale la pena que esto rompa nada
            pass


def _save_card_payload(payload: dict[str, Any], output_dir: Path) -> Path:
    output_path = output_dir / f"tarjeta-{datetime.now().strftime('%Y-%m-%d')}.json"
    write_json(output_path, payload)
    return output_path


def _is_logged_in_url(url: str) -> bool:
    return LOGGED_IN_URL_HINT in (url or "")


def _is_logged_in(page: Any) -> bool:
    return _is_logged_in_url(page.url)


def _login(
    page: Any,
    *,
    url: str,
    documento: str,
    password: str,
    wait_ms: int,
    settle_ms: int,
    attempts: int,
) -> bool:
    """Completa el formulario y confirma que Itau redirigio a itaulink.

    El click solo no alcanza: si el JS del form todavia no quedo bindeado el submit
    no sale y la pagina se queda muda, sin ningun POST a doLogin. Por eso esperamos
    settle_ms antes de clickear y despues verificamos el redirect en vez de asumir
    que entramos.
    """
    attempts = max(attempts, 1)
    per_attempt_ms = max(wait_ms // attempts, 5000)

    for attempt in range(1, attempts + 1):
        if _is_logged_in(page):
            return True

        try:
            page.locator("#documento").wait_for(state="visible", timeout=per_attempt_ms)
        except PlaywrightTimeoutError:
            print(f"No aparecio el formulario de login en el intento {attempt}/{attempts}.")
            if attempt < attempts:
                page.goto(url, wait_until="domcontentloaded", timeout=per_attempt_ms)
            continue

        if settle_ms > 0:
            page.wait_for_timeout(settle_ms)

        page.locator("#documento").fill(documento)
        page.locator("#pass").fill(password)
        page.locator("#vprocesar").click()

        try:
            # `commit` y no el `load` que trae por default: lo unico que nos importa
            # es que la navegacion del submit haya sido aceptada. La home de itaulink
            # arrastra trackers (we-stats, qualtrics, googlesyndication) que estiran
            # el `load` mas alla del presupuesto del intento, y ahi el wait explota
            # con el redirect ya hecho. Cada paso siguiente espera su propio elemento.
            page.wait_for_url(
                _is_logged_in_url, wait_until="commit", timeout=per_attempt_ms
            )
        except PlaywrightTimeoutError:
            # Un timeout no prueba que el submit no haya salido. Si la URL ya es la de
            # itaulink estamos adentro, y volver al form por las dudas tira una sesion
            # buena para reintentar exactamente lo mismo.
            if _is_logged_in(page):
                print(
                    f"El login redirigio tarde en el intento {attempt}/{attempts}; "
                    f"estoy en {page.url}."
                )
                return True
            print(
                f"El login no avanzo en el intento {attempt}/{attempts}; "
                f"sigo en {page.url} (el submit no salio)."
            )
            if attempt < attempts:
                page.goto(url, wait_until="domcontentloaded", timeout=per_attempt_ms)
            continue

        print(f"Login OK en el intento {attempt}/{attempts}; estoy en {page.url}.")
        return True

    return False


TOKEN_SELECT_SELECTOR = "#select-token"
TOKEN_INPUT_SELECTOR = "#load-token"
# Opciones del <select> de Itau (ver pedido_token.js). Por defecto SMS: el
# iToken cambia cada pocos segundos y vence antes de llegar por Telegram; el
# codigo por SMS dura varios minutos. ITAU_TOKEN_TYPE=itoken vuelve al otro.
TOKEN_TYPE_SMS = "sms"
TOKEN_TYPE_ITOKEN = "itoken"
TOKEN_TYPE_ENV_VAR = "ITAU_TOKEN_TYPE"
SEND_SMS_BUTTON_SELECTOR = "button.generar-token"
SECURE_LOGIN_TOKEN_ATTEMPTS = 3
SECURE_LOGIN_SUBMIT_WAIT_MS = 20000


CONTINUE_SELECTOR = "#continuar"


def _submit_secure_login_token(page: Any, token: str) -> None:
    token_input = page.locator(TOKEN_INPUT_SELECTOR)
    token_input.fill(token)
    # El "Continuar" no es un <button> ni esta dentro de #section-token, y Enter
    # en el input no envia el form: se clickea por id.
    continue_button = page.locator(CONTINUE_SELECTOR)
    if continue_button.count() == 0:
        print(f"No encontre {CONTINUE_SELECTOR} en el inicio seguro; pruebo con Enter.")
        token_input.press("Enter")
        return
    try:
        continue_button.first.click(timeout=5000)
    except PlaywrightTimeoutError:
        # Si Playwright no lo ve clickeable (oculto o tapado), el click por JS
        # dispara el mismo handler.
        print(f"{CONTINUE_SELECTOR} no quedo clickeable; lo disparo por JS.")
        continue_button.first.evaluate("element => element.click()")


def _pass_secure_login(
    page: Any,
    *,
    headless: bool,
    wait_ms: int,
    ask_token: Optional[Callable[[int], Optional[str]]] = None,
    token_type: str = TOKEN_TYPE_SMS,
) -> bool:
    """Pasa la pantalla de iToken/SMS que Itau muestra tras el login.

    El codigo no se automatiza: es el segundo factor del banco. Con `ask_token`
    se elige SMS (o iToken), se le pide a Itau que lo mande y se te pide el codigo
    por Telegram; sin eso, con el navegador visible, se espera a que lo ingreses
    a mano en la ventana.
    """
    if SECURE_LOGIN_PATH not in page.url:
        return True

    if ask_token is not None:
        try:
            page.select_option(TOKEN_SELECT_SELECTOR, value=token_type, timeout=wait_ms)
            if token_type == TOKEN_TYPE_SMS:
                page.locator(SEND_SMS_BUTTON_SELECTOR).click(timeout=wait_ms)
                print("Le pedi a Itau que mande el codigo por SMS.")
            page.locator(TOKEN_INPUT_SELECTOR).wait_for(state="visible", timeout=wait_ms)
        except PlaywrightTimeoutError:
            print(f"No pude preparar el inicio seguro por {token_type} (no aparecio el selector o el campo).")
            return False

        for attempt in range(1, SECURE_LOGIN_TOKEN_ATTEMPTS + 1):
            try:
                token = ask_token(attempt)
            except Exception as error:  # noqa: BLE001 - sin codigo no hay corrida, pero se cierra prolijo
                print(f"No pude pedir el codigo por Telegram: {error}")
                return False
            if token is None:
                print("No llego el codigo por Telegram a tiempo.")
                return False
            _submit_secure_login_token(page, token)
            try:
                page.wait_for_url(
                    lambda current: SECURE_LOGIN_PATH not in current,
                    wait_until="commit",
                    timeout=SECURE_LOGIN_SUBMIT_WAIT_MS,
                )
            except PlaywrightTimeoutError:
                print(f"Itau no acepto el codigo (intento {attempt}/{SECURE_LOGIN_TOKEN_ATTEMPTS}).")
                continue
            print(f"Inicio seguro superado con el codigo de Telegram; estoy en {page.url}.")
            return True
        return False

    if headless:
        print(
            "Itau pide iToken/SMS (inicio seguro) y el navegador es headless: no hay donde "
            "ingresarlo. Configura Telegram o corre con --no-headless e ingresalo a mano."
        )
        return False

    print(
        "Itau pide iToken/SMS (inicio seguro): ingresa el codigo en la ventana del navegador. "
        f"Espero {wait_ms // 60000} minutos."
    )
    try:
        page.wait_for_url(
            lambda current: SECURE_LOGIN_PATH not in current, wait_until="commit", timeout=wait_ms
        )
    except PlaywrightTimeoutError:
        print("Nadie ingreso el codigo del inicio seguro a tiempo.")
        return False

    print(f"Inicio seguro superado; estoy en {page.url}.")
    return True


def _load_account_by_clicks(
    page: Any,
    captured: dict[str, Any],
    *,
    account_href: Optional[str],
    wait_ms: int,
    settle_ms: int,
    mes_actual_attempts: int,
) -> None:
    """Camino de respaldo: recorre las pantallas hasta que la pagina pida el mes.

    El JSON lo atrapa el listener de respuestas de `run_scrape` y queda en
    `captured`.
    """
    _click_when_visible(
        page,
        "#cajasDeAhorro",
        wait_ms=wait_ms,
        success_message="Click realizado en #cajasDeAhorro.",
        failure_message="No aparecio #cajasDeAhorro dentro del tiempo de espera.",
    )

    if account_href:
        href_selector = f'a[href="{account_href}"]'
        _click_when_visible(
            page,
            href_selector,
            wait_ms=wait_ms,
            success_message=f"Click realizado en {href_selector}.",
            failure_message=f"No aparecio ningun link con href={account_href} dentro del tiempo de espera.",
        )
        try:
            page.wait_for_load_state("networkidle", timeout=wait_ms)
        except PlaywrightTimeoutError:
            pass
    else:
        print("No se configuro --account-href o ITAU_ACCOUNT_HREF; omito el click del link final.")

    poll_ms = 500
    attempt_budget_ms = max(wait_ms // max(mes_actual_attempts, 1), poll_ms)
    for attempt in range(1, mes_actual_attempts + 1):
        if captured["payload"] is not None:
            break

        clicked = _click_when_visible(
            page,
            "a#linkMesActual",
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            success_message=(
                "Click realizado en a#linkMesActual para forzar la carga del mes actual "
                f"(intento {attempt}/{mes_actual_attempts})."
            ),
            failure_message="No aparecio a#linkMesActual dentro del tiempo de espera.",
        )
        if not clicked:
            break

        elapsed_ms = 0
        while captured["payload"] is None and elapsed_ms < attempt_budget_ms:
            page.wait_for_timeout(poll_ms)
            elapsed_ms += poll_ms

        if captured["payload"] is None and attempt < mes_actual_attempts:
            print(f"Sin JSON tras el intento {attempt}; reintento el click.")


def run_scrape(
    *,
    documento: str,
    password: str,
    url: str = DEFAULT_URL,
    account_href: Optional[str] = None,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    headless: bool = False,
    wait_ms: int = 60000,
    settle_ms: int = DEFAULT_SETTLE_MS,
    mes_actual_attempts: int = DEFAULT_MES_ACTUAL_ATTEMPTS,
    login_attempts: int = DEFAULT_LOGIN_ATTEMPTS,
    scrape_card: bool = True,
    profile_dir: Path = BROWSER_PROFILE_DIR,
    browser_channel: Optional[str] = DEFAULT_BROWSER_CHANNEL,
    ask_token: Optional[Callable[[int], Optional[str]]] = None,
    secure_login_wait_ms: int = DEFAULT_SECURE_LOGIN_WAIT_MS,
) -> Optional[Path]:
    captured: dict[str, Any] = {"payload": None, "url": None}

    def _capture_movimientos_response(response: Response) -> None:
        try:
            payload = response.json()
        except Exception:
            return

        matched_payload = _extract_movimientos_payload(payload)
        if matched_payload is None:
            return

        captured["payload"] = matched_payload
        captured["url"] = response.url
        print(f"JSON de movimientos del mes actual detectado en {response.url}")

    with sync_playwright() as playwright:
        # Un contexto persistente y no `launch` + `new_page`: ver BROWSER_PROFILE_DIR.
        profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            browser = playwright.chromium.launch_persistent_context(
                str(profile_dir), headless=headless, channel=browser_channel
            )
        except PlaywrightError as error:
            if browser_channel is None:
                raise
            print(f"aviso: no pude abrir el navegador {browser_channel!r} ({error}); uso Chromium.")
            browser = playwright.chromium.launch_persistent_context(str(profile_dir), headless=headless)
        page = browser.pages[0] if browser.pages else browser.new_page()
        page.route("**/*", _block_trackers)
        page.on("request", _log_request)
        page.on("response", _log_response)
        page.on("response", _capture_movimientos_response)
        xhr_headers = XhrHeaderRecorder()
        page.on("request", xhr_headers)
        # Se registra antes del goto para que cubra tambien el login: si el modal
        # llega a aparecer ahi, el click en #vprocesar tampoco se pierde.
        _register_promo_modal_handler(page)
        # Sin timeout explicito goto usa el default de 30s de Playwright e ignora
        # wait_ms, que es lo que respeta el resto de las esperas del scraper.
        page.goto(url, wait_until="domcontentloaded", timeout=wait_ms)

        if not _login(
            page,
            url=url,
            documento=documento,
            password=password,
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            attempts=login_attempts,
        ):
            # Sin login no tiene sentido esperar los selectores de adentro: son
            # minutos de timeouts para terminar igual sin data.
            print(f"No pude loguearme en {url} despues de {max(login_attempts, 1)} intentos.")
            browser.close()
            return None

        token_type = os.environ.get(TOKEN_TYPE_ENV_VAR, "").strip().lower() or TOKEN_TYPE_SMS
        if ask_token is None:
            ask_token = telegram_token_prompt_from_env(token_type)
        if not _pass_secure_login(
            page,
            headless=headless,
            wait_ms=secure_login_wait_ms,
            ask_token=ask_token,
            token_type=token_type,
        ):
            browser.close()
            return None

        direct_payload = None
        if account_href:
            headers = xhr_headers.wait(page)
            direct_payload, direct_url = fetch_account_movements(
                page, account_href, headers, timeout_ms=wait_ms, accept=_extract_movimientos_payload
            )
            if direct_payload is not None:
                captured["payload"] = direct_payload
                captured["url"] = direct_url
                print(f"JSON de movimientos del mes actual pedido directo a {direct_url}")
        if direct_payload is None:
            print("Sin pedido directo a la cuenta; recorro las pantallas.")
            _load_account_by_clicks(
                page,
                captured,
                account_href=account_href,
                wait_ms=wait_ms,
                settle_ms=settle_ms,
                mes_actual_attempts=mes_actual_attempts,
            )

        if captured["payload"] is not None:
            saved_path = _save_payload(captured["payload"], output_dir)
            print(f"JSON guardado en {saved_path}")
            print(f"Endpoint detectado: {captured['url']}")

            # La tarjeta va al final y nunca puede tumbar la corrida: el pago de
            # tarjeta es casi un cuarto del gasto, pero el resumen diario tiene
            # que salir igual si el sitio no colabora.
            if scrape_card:
                card_payload = _fetch_card_direct(
                    page, output_dir, xhr_headers.wait(page, timeout_ms=0), timeout_ms=wait_ms
                )
                if card_payload is None:
                    try:
                        card_payload = scrape_credit_card(page, wait_ms=wait_ms, settle_ms=settle_ms)
                    except Exception as error:  # noqa: BLE001 - Playwright levanta de todo
                        print(f"aviso: fallo el scraping de la tarjeta: {error}")
                        card_payload = None
                if card_payload is not None:
                    print(f"Movimientos de tarjeta guardados en {_save_card_payload(card_payload, output_dir)}")
                else:
                    print("aviso: no pude leer los movimientos de la tarjeta; sigo con la cuenta.")

            print("Data guardada; cierro el navegador.")
            browser.close()
            return saved_path

        print("No detecte una respuesta JSON con movimientosMesActual dentro del tiempo de espera.")
        print(f"Navegador abierto durante {wait_ms / 1000:.0f} segundos para inspeccion.")
        page.wait_for_timeout(wait_ms)
        browser.close()
        return None


def main() -> None:
    args = _parse_args()
    if args.env_file:
        load_env_file(Path(args.env_file), required=Path(args.env_file) != DEFAULT_ENV_FILE)

    documento = args.documento or os.environ.get("ITAU_DOCUMENTO", "").strip()
    password = args.password or os.environ.get("ITAU_PASSWORD", "").strip()
    account_href = args.account_href or os.environ.get("ITAU_ACCOUNT_HREF")

    if not documento:
        raise SystemExit(
            "Falta el documento. Pasalo con --documento 12345678 o defini ITAU_DOCUMENTO."
        )

    if not password:
        raise SystemExit(
            "Falta la contraseña. Pasala con --password tu_contraseña o defini ITAU_PASSWORD."
        )
    run_scrape(
        documento=documento,
        password=password,
        url=args.url,
        account_href=account_href,
        output_dir=args.output_dir,
        headless=args.headless,
        wait_ms=args.wait_ms,
        settle_ms=args.settle_ms,
        mes_actual_attempts=args.mes_actual_attempts,
        login_attempts=args.login_attempts,
        scrape_card=args.card,
    )


if __name__ == "__main__":
    main()
