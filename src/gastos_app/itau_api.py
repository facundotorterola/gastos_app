from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request, urlopen

from gastos_app.config import ROOT_DIR
from gastos_app.storage import write_json


DEFAULT_ITAU_DATA_PATH = ROOT_DIR / "src" / "notifier" / "data" / "data.json"
DEFAULT_ENV_FILE = ROOT_DIR / ".env"


@dataclass
class ItauRequestConfig:
    url: str
    raw_payload: str
    cookie: str
    csrf_token: str
    referer: Optional[str] = None
    origin: Optional[str] = None
    user_agent: str = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
    )
    timeout_seconds: float = 30.0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Consulta saldo/movimientos de Itaú usando variables de entorno.")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Archivo .env a cargar antes de leer variables de entorno.",
    )
    parser.add_argument("--url", help="Override para la URL del endpoint.")
    parser.add_argument("--payload", help="Payload x-www-form-urlencoded crudo.")
    parser.add_argument("--timeout", type=float, default=30.0, help="Timeout de la request en segundos.")
    parser.add_argument(
        "--save-response",
        type=Path,
        help="Ruta opcional donde guardar el JSON devuelto.",
    )
    parser.add_argument(
        "--save-to-notifier-data",
        action="store_true",
        help="Guarda la respuesta en src/notifier/data/data.json.",
    )
    parser.add_argument(
        "--print-json",
        action="store_true",
        help="Imprime el JSON completo además del saldo detectado.",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Valida la configuración cargada y sale sin hacer la request.",
    )
    return parser.parse_args()


def _require_env(name: str, override: Optional[str] = None) -> str:
    value = override if override is not None else os.environ.get(name, "")
    value = value.strip()
    if not value:
        raise ValueError(f"Falta configurar {name}.")
    return value


def _parse_env_line(raw_line: str) -> Optional[tuple[str, str]]:
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return None
    if line.startswith("export "):
        line = line[len("export ") :].strip()
    if "=" not in line:
        return None

    key, value = line.split("=", 1)
    key = key.strip()
    value = value.strip()

    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1]

    if not key:
        return None
    return key, value


def load_env_file(path: Path, *, required: bool = False) -> None:
    if not path.exists():
        if required:
            raise ValueError(f"No existe el archivo de entorno: {path}")
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        parsed = _parse_env_line(raw_line)
        if parsed is None:
            continue
        key, value = parsed
        os.environ.setdefault(key, value)


def normalize_raw_payload(raw_payload: str) -> str:
    if "=" not in raw_payload:
        return raw_payload
    parsed_pairs = parse_qsl(raw_payload, keep_blank_values=True)
    if parsed_pairs:
        return urlencode(parsed_pairs)
    return raw_payload


def load_itau_request_config(args: argparse.Namespace) -> ItauRequestConfig:
    env_file = Path(args.env_file) if args.env_file else None
    if env_file is not None:
        load_env_file(env_file, required=env_file != DEFAULT_ENV_FILE)

    url = _require_env("ITAU_BALANCE_URL", args.url)
    raw_payload = _require_env("ITAU_BALANCE_PAYLOAD", args.payload)
    cookie = _require_env("ITAU_COOKIE")
    csrf_token = _require_env("ITAU_CSRF_TOKEN")
    referer = os.environ.get("ITAU_REFERER")
    origin = os.environ.get("ITAU_ORIGIN")

    if not origin:
        split = urlsplit(url)
        origin = f"{split.scheme}://{split.netloc}"

    return ItauRequestConfig(
        url=url,
        raw_payload=normalize_raw_payload(raw_payload),
        cookie=cookie,
        csrf_token=csrf_token,
        referer=referer,
        origin=origin,
        timeout_seconds=args.timeout,
    )


def build_itau_headers(config: ItauRequestConfig) -> dict[str, str]:
    headers = {
        "accept": "application/json, text/javascript, */*; q=0.01",
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
        "cookie": config.cookie,
        "origin": config.origin or "",
        "user-agent": config.user_agent,
        "x-csrf-token": config.csrf_token,
        "x-requested-with": "XMLHttpRequest",
    }
    if config.referer:
        headers["referer"] = config.referer
    return headers


def fetch_itau_payload(config: ItauRequestConfig) -> Any:
    encoded_payload = config.raw_payload.encode("utf-8")
    request = Request(
        config.url,
        data=encoded_payload,
        headers=build_itau_headers(config),
        method="POST",
    )
    with urlopen(request, timeout=config.timeout_seconds) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        body = response.read().decode(charset)
    return json.loads(body)


def _coerce_float(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip().replace("$", "").replace(" ", "")
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _lookup_path(payload: Any, path: tuple[str, ...]) -> Any:
    current = payload
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _find_numeric_value(payload: Any, preferred_keys: tuple[str, ...]) -> Optional[float]:
    if isinstance(payload, dict):
        for key in preferred_keys:
            if key in payload:
                parsed = _coerce_float(payload[key])
                if parsed is not None:
                    return parsed
        for value in payload.values():
            found = _find_numeric_value(value, preferred_keys)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_numeric_value(item, preferred_keys)
            if found is not None:
                return found
    return None


def extract_balance(payload: Any) -> Optional[float]:
    preferred_paths = [
        ("itaulink_msg", "data", "movimientosMesActual", "saldoFinal"),
        ("itaulink_msg", "data", "movimientosMesActual", "saldoAnterior"),
        ("saldoFinal",),
        ("saldoDisponible",),
        ("saldo",),
        ("balance",),
    ]
    for path in preferred_paths:
        candidate = _lookup_path(payload, path)
        parsed = _coerce_float(candidate)
        if parsed is not None:
            return parsed
    return _find_numeric_value(payload, ("saldoFinal", "saldoDisponible", "saldo", "balance"))


def _redact_secret(value: str, *, prefix: int = 6, suffix: int = 4) -> str:
    if len(value) <= prefix + suffix:
        return "*" * len(value)
    return f"{value[:prefix]}...{value[-suffix:]}"


def print_config_check(config: ItauRequestConfig) -> None:
    print("Configuracion Itaú cargada correctamente.")
    print(f"URL: {config.url}")
    print(f"Origin: {config.origin}")
    print(f"Referer configurado: {'si' if config.referer else 'no'}")
    print(f"Payload: {_redact_secret(config.raw_payload, prefix=16, suffix=12)} ({len(config.raw_payload)} chars)")
    print(f"Cookie configurada: si ({len(config.cookie)} chars)")
    print(f"CSRF token: {_redact_secret(config.csrf_token)}")


def main() -> None:
    args = _parse_args()
    config = load_itau_request_config(args)

    if args.check_config:
        print_config_check(config)
        return

    payload = fetch_itau_payload(config)
    balance = extract_balance(payload)

    if args.save_response:
        write_json(args.save_response, payload)
    if args.save_to_notifier_data:
        write_json(DEFAULT_ITAU_DATA_PATH, payload)

    if balance is None:
        print("No pude detectar un saldo en la respuesta.")
    else:
        print(f"Saldo detectado: {balance:,.2f}")

    if args.print_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
