from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from gastos_app.itau_api import DEFAULT_ENV_FILE, load_env_file
from gastos_app.notifier import (
    build_notification_messages,
    configure_stdout,
    load_notification_transactions,
)


WHATSAPP_CHANNEL = "whatsapp"
TELEGRAM_CHANNEL = "telegram"
SUPPORTED_CHANNELS = (WHATSAPP_CHANNEL, TELEGRAM_CHANNEL)

# Mensajes cuyo fallo deja un aviso en vez de cortar la corrida. El runner
# reintenta cuando el exit code no es cero, y eso duplicaria el resumen diario
# que ya salio bien.
OPTIONAL_MESSAGE_KINDS = ("shared", "fortnight")


@dataclass
class CallMeBotConfig:
    phone: str
    apikey: str
    timeout_seconds: float = 30.0


@dataclass
class TelegramConfig:
    bot_token: str
    chat_id: str
    timeout_seconds: float = 30.0


@dataclass
class DeliveryResult:
    channel: str
    status_code: int
    response_body: str


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Envia el resumen diario de gastos por mensajeria.")
    parser.add_argument(
        "--channel",
        action="append",
        choices=SUPPORTED_CHANNELS,
        default=[],
        help="Canal de envio. Repeti el flag para enviar por multiples canales.",
    )
    parser.add_argument("--date", help="Fecha objetivo en formato YYYY-MM-DD.")
    parser.add_argument("--source", type=Path, help="JSON fuente opcional para los movimientos.")
    parser.add_argument(
        "--text",
        help="Envia este texto literal en vez del resumen diario. Sirve para avisos de error.",
    )
    parser.add_argument(
        "--text-file",
        type=Path,
        help=(
            "Igual que --text pero leyendo el contenido de un archivo UTF-8. Usalo para "
            "mensajes multilinea: PowerShell parte los argumentos con saltos de linea."
        ),
    )
    parser.add_argument(
        "--today",
        help="Fecha actual en formato YYYY-MM-DD para pruebas o simulaciones.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Archivo .env a cargar antes de leer variables de entorno.",
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="Timeout del envio en segundos.")
    parser.add_argument(
        "--only",
        choices=("daily", "shared", "fortnight"),
        help="Envia solo uno de los mensajes: diario, compartido o informe quincenal.",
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
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Imprime el mensaje y valida configuracion sin enviar nada.",
    )
    parser.add_argument(
        "--print-message",
        action="store_true",
        help="Imprime el mensaje generado antes de enviarlo.",
    )
    return parser.parse_args()


def _parse_iso_date(value: str) -> date:
    return date.fromisoformat(value)


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"Falta configurar {name}.")
    return value


def load_callmebot_config(*, timeout_seconds: float) -> CallMeBotConfig:
    return CallMeBotConfig(
        phone=_require_env("CALLMEBOT_PHONE"),
        apikey=_require_env("CALLMEBOT_APIKEY"),
        timeout_seconds=timeout_seconds,
    )


def load_telegram_config(*, timeout_seconds: float) -> TelegramConfig:
    return TelegramConfig(
        bot_token=_require_env("TELEGRAM_BOT_TOKEN"),
        chat_id=_require_env("TELEGRAM_CHAT_ID"),
        timeout_seconds=timeout_seconds,
    )


def build_callmebot_url(message: str, config: CallMeBotConfig) -> str:
    query = urlencode(
        {
            "phone": config.phone,
            "text": message,
            "apikey": config.apikey,
        }
    )
    return f"https://api.callmebot.com/whatsapp.php?{query}"


def build_telegram_request(message: str, config: TelegramConfig) -> Request:
    payload = urlencode(
        {
            "chat_id": config.chat_id,
            "text": message,
        }
    ).encode("utf-8")
    return Request(
        f"https://api.telegram.org/bot{config.bot_token}/sendMessage",
        data=payload,
        headers={"content-type": "application/x-www-form-urlencoded; charset=UTF-8"},
        method="POST",
    )


# Telegram corta el pie de una foto en 1024 caracteres, asi que el informe largo
# no puede ir de caption: va como mensaje aparte, justo despues de la imagen.
TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_BOUNDARY = "----gastosappformboundary"


def _multipart_body(
    fields: dict[str, str],
    *,
    file_field: str,
    filename: str,
    content: bytes,
    content_type: str,
    boundary: str = TELEGRAM_BOUNDARY,
) -> bytes:
    """Cuerpo multipart armado a mano: subir un archivo es el unico lugar donde
    urlencode no alcanza, y no vale la pena una dependencia para esto."""
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts)


def build_telegram_photo_request(
    image_path: Path,
    caption: str,
    config: TelegramConfig,
) -> Request:
    fields = {"chat_id": config.chat_id}
    if caption:
        fields["caption"] = caption[:TELEGRAM_CAPTION_LIMIT]
    body = _multipart_body(
        fields,
        file_field="photo",
        filename=image_path.name,
        content=image_path.read_bytes(),
        content_type="image/png",
    )
    return Request(
        f"https://api.telegram.org/bot{config.bot_token}/sendPhoto",
        data=body,
        headers={"content-type": f"multipart/form-data; boundary={TELEGRAM_BOUNDARY}"},
        method="POST",
    )


def send_telegram_photo(
    image_path: Path,
    caption: str,
    config: TelegramConfig,
    *,
    opener: Callable[..., object] = urlopen,
) -> DeliveryResult:
    request = build_telegram_photo_request(image_path, caption, config)
    with opener(request, timeout=config.timeout_seconds) as response:
        return DeliveryResult(
            channel=TELEGRAM_CHANNEL,
            status_code=getattr(response, "status", 200),
            response_body=_read_response_body(response),
        )


def _read_response_body(response: object) -> str:
    headers = getattr(response, "headers", None)
    charset_getter = getattr(headers, "get_content_charset", None)
    charset = charset_getter() if callable(charset_getter) else None
    body = response.read()
    if isinstance(body, bytes):
        return body.decode(charset or "utf-8")
    return str(body)


def send_whatsapp_message(
    message: str,
    config: CallMeBotConfig,
    *,
    opener: Callable[..., object] = urlopen,
) -> DeliveryResult:
    request = Request(build_callmebot_url(message, config), method="GET")
    with opener(request, timeout=config.timeout_seconds) as response:
        return DeliveryResult(
            channel=WHATSAPP_CHANNEL,
            status_code=getattr(response, "status", 200),
            response_body=_read_response_body(response),
        )


def send_telegram_message(
    message: str,
    config: TelegramConfig,
    *,
    opener: Callable[..., object] = urlopen,
) -> DeliveryResult:
    request = build_telegram_request(message, config)
    with opener(request, timeout=config.timeout_seconds) as response:
        return DeliveryResult(
            channel=TELEGRAM_CHANNEL,
            status_code=getattr(response, "status", 200),
            response_body=_read_response_body(response),
        )


def deliver_message(message: str, channels: list[str], *, timeout_seconds: float) -> list[DeliveryResult]:
    if not channels:
        raise ValueError("Tenes que indicar al menos un --channel.")

    results: list[DeliveryResult] = []
    for channel in channels:
        if channel == WHATSAPP_CHANNEL:
            results.append(send_whatsapp_message(message, load_callmebot_config(timeout_seconds=timeout_seconds)))
            continue
        if channel == TELEGRAM_CHANNEL:
            results.append(send_telegram_message(message, load_telegram_config(timeout_seconds=timeout_seconds)))
            continue
        raise ValueError(f"Canal no soportado: {channel}")
    return results


def _caption_for(kind: str, message: str) -> str:
    """Primera linea del mensaje, para que la foto diga de que periodo es."""
    first_line = message.strip().splitlines()[0] if message.strip() else ""
    return first_line[:TELEGRAM_CAPTION_LIMIT]


def deliver_notification_messages(
    messages: list[tuple[str, str]],
    channels: list[str],
    *,
    timeout_seconds: float,
) -> tuple[list[DeliveryResult], list[str]]:
    """Envia cada mensaje del dia y devuelve `(resultados, avisos)`.

    Un fallo en el resumen diario corta la corrida, pero uno en el mensaje de gastos
    compartidos solo deja un aviso: el runner reintenta la corrida entera cuando el
    exit code no es cero, y eso duplicaria un diario que ya salio.
    """
    results: list[DeliveryResult] = []
    warnings: list[str] = []
    for item in messages:
        kind, message = tuple(item)
        image_path = getattr(item, "image_path", None)
        try:
            if image_path is not None and TELEGRAM_CHANNEL in channels:
                # La imagen primero: en el chat queda arriba del detalle, que es
                # como se lee. Si falla, el informe de texto sale igual.
                try:
                    results.append(
                        send_telegram_photo(
                            Path(image_path),
                            _caption_for(kind, message),
                            load_telegram_config(timeout_seconds=timeout_seconds),
                        )
                    )
                except Exception as error:  # noqa: BLE001 - urlopen levanta de todo
                    warnings.append(f"No pude enviar la imagen del informe: {error}")
            results.extend(deliver_message(message, channels, timeout_seconds=timeout_seconds))
        except Exception as error:  # noqa: BLE001 - urlopen levanta de todo
            if kind not in OPTIONAL_MESSAGE_KINDS:
                raise
            warnings.append(f"No pude enviar el mensaje '{kind}': {error}")
    return results, warnings


def report_delivery(results: list[DeliveryResult], warnings: list[str]) -> None:
    for result in results:
        preview = result.response_body.strip().replace("\n", " ")
        if len(preview) > 120:
            preview = f"{preview[:117]}..."
        print(f"{result.channel}: enviado ({result.status_code})")
        if preview:
            print(f"respuesta: {preview}")
    for warning in warnings:
        print(f"aviso: {warning}")


def main() -> None:
    configure_stdout()
    args = _parse_args()
    if args.env_file:
        load_env_file(Path(args.env_file), required=Path(args.env_file) != DEFAULT_ENV_FILE)

    if args.text_file:
        # utf-8-sig porque Set-Content de PowerShell escribe BOM.
        messages = [("text", args.text_file.read_text(encoding="utf-8-sig").rstrip("\n"))]
    elif args.text:
        # Un aviso de error no puede depender de leer los movimientos: justamente
        # se manda cuando el scraping no dejo data que leer.
        messages = [("text", args.text)]
    else:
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

        if args.only:
            # Se filtra el mensaje entero y no `(kind, texto)`: rearmar la tupla
            # perdia el adjunto y el informe quincenal salia sin su imagen.
            messages = [item for item in messages if tuple(item)[0] == args.only]
            if not messages:
                raise SystemExit(f"No hay mensaje de tipo '{args.only}' para enviar hoy.")

    if args.print_message or args.dry_run:
        for kind, message in messages:
            print(f"--- {kind} ---")
            print(message)
            print("")

    if args.dry_run:
        if not args.channel:
            raise SystemExit("Tenes que indicar al menos un --channel.")
        for channel in args.channel:
            if channel == WHATSAPP_CHANNEL:
                load_callmebot_config(timeout_seconds=args.timeout)
            elif channel == TELEGRAM_CHANNEL:
                load_telegram_config(timeout_seconds=args.timeout)
        print(f"Dry run OK para: {', '.join(args.channel)} ({len(messages)} mensaje(s))")
        return

    try:
        results, warnings = deliver_notification_messages(
            messages, args.channel, timeout_seconds=args.timeout
        )
    except ValueError as error:
        raise SystemExit(str(error)) from None

    report_delivery(results, warnings)


if __name__ == "__main__":
    main()
