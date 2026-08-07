from __future__ import annotations

import argparse
from datetime import datetime
import os
from pathlib import Path
from typing import Any
from typing import Optional

from playwright.sync_api import Request
from playwright.sync_api import Response
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from gastos_app.config import ROOT_DIR
from gastos_app.itau_api import DEFAULT_ENV_FILE, load_env_file
from gastos_app.storage import write_json


DEFAULT_URL = "https://www.itau.com.uy/inst/"
LOGIN_URL_HINTS = ("login", "auth", "token", "session", "procesar", "documento")
DEFAULT_OUTPUT_DIR = ROOT_DIR / "src" / "notifier" / "data"
# El link del mes actual aparece visible antes de que el JS que dispara el XHR
# quede bindeado; sin esta espera el click no produce ninguna request.
DEFAULT_SETTLE_MS = 2500
DEFAULT_MES_ACTUAL_ATTEMPTS = 3
DEFAULT_LOGIN_ATTEMPTS = 3
# Despues del login exitoso Itau redirige de itau.com.uy a itaulink.com.uy; si la
# URL no cambia de host el submit no salio, por mas que el click se haya hecho.
LOGGED_IN_URL_HINT = "itaulink.com.uy"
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
        "--login-attempts",
        type=int,
        default=DEFAULT_LOGIN_ATTEMPTS,
        help="Cantidad de submits a reintentar en el login hasta que Itau redirija a itaulink.",
    )
    return parser.parse_args()


BLOCKED_PATHS = ("/ccm/collect", "/rmkt/collect", "/pagead/viewthroughconversion")


def _block_trackers(route: Any) -> None:
    url = route.request.url.lower()
    if any(host in url for host in BLOCKED_HOSTS) or any(path in url for path in BLOCKED_PATHS):
        route.abort()
        return
    route.continue_()


def _log_request(request: Request) -> None:
    url = request.url.lower()
    if request.method == "POST" or any(hint in url for hint in LOGIN_URL_HINTS):
        print(f">>> {request.method} {request.url}")
        if request.post_data:
            print(f"    payload: {request.post_data}")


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
        page.locator(selector).wait_for(state="visible", timeout=wait_ms)
        if settle_ms > 0:
            page.wait_for_timeout(settle_ms)
        page.locator(selector).click()
        print(success_message)
        return True
    except PlaywrightTimeoutError:
        print(failure_message)
        return False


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
            page.wait_for_url(_is_logged_in_url, timeout=per_attempt_ms)
        except PlaywrightTimeoutError:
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
        browser = playwright.chromium.launch(headless=headless)
        page = browser.new_page()
        page.route("**/*", _block_trackers)
        page.on("request", _log_request)
        page.on("response", _log_response)
        page.on("response", _capture_movimientos_response)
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

        if captured["payload"] is not None:
            saved_path = _save_payload(captured["payload"], output_dir)
            print(f"JSON guardado en {saved_path}")
            print(f"Endpoint detectado: {captured['url']}")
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
    )


if __name__ == "__main__":
    main()
