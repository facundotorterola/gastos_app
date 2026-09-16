from __future__ import annotations

import argparse
from datetime import date
import os
from pathlib import Path

from gastos_app.itau_api import DEFAULT_ENV_FILE, load_env_file
from gastos_app.notifier import (
    build_notification_messages,
    configure_stdout,
    load_notification_transactions,
)
from gastos_app.notifier_delivery import (
    SUPPORTED_CHANNELS,
    deliver_notification_messages,
    load_callmebot_config,
    load_telegram_config,
    report_delivery,
)
from gastos_app.scrapper import DEFAULT_OUTPUT_DIR, DEFAULT_URL, run_scrape


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ejecuta el scrapping de Itaú y luego envia el resumen diario actualizado."
    )
    parser.add_argument(
        "--channel",
        action="append",
        choices=SUPPORTED_CHANNELS,
        default=[],
        help="Canal de envio. Repeti el flag para enviar por multiples canales.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Archivo .env a cargar antes de leer variables de entorno.",
    )
    parser.add_argument("--documento", help="Override para ITAU_DOCUMENTO.")
    parser.add_argument("--password", help="Override para ITAU_PASSWORD.")
    parser.add_argument("--url", help="Override para la URL objetivo del scraper.")
    parser.add_argument("--account-href", help="Override para ITAU_ACCOUNT_HREF.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directorio donde guardar el JSON con movimientos.",
    )
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Ejecuta el navegador sin interfaz grafica. Usa --no-headless para depurar.",
    )
    parser.add_argument("--wait-ms", type=int, default=60000, help="Timeout del scraper en milisegundos.")
    parser.add_argument("--timeout", type=float, default=30.0, help="Timeout del envio en segundos.")
    parser.add_argument("--date", help="Fecha objetivo en formato YYYY-MM-DD.")
    parser.add_argument("--today", help="Fecha actual en formato YYYY-MM-DD para pruebas o simulaciones.")
    parser.add_argument(
        "--no-shared",
        action="store_true",
        help="No manda el mensaje de gastos compartidos de los lunes.",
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
        help="Ejecuta el scraping y valida el envio, pero no manda mensajes.",
    )
    parser.add_argument(
        "--print-message",
        action="store_true",
        help="Imprime el mensaje generado antes de enviarlo.",
    )
    return parser.parse_args()


def _parse_iso_date(value: str) -> date:
    return date.fromisoformat(value)


def _validate_delivery_config(channels: list[str], *, timeout_seconds: float) -> None:
    if not channels:
        raise ValueError("Tenes que indicar al menos un --channel.")

    for channel in channels:
        if channel == "whatsapp":
            load_callmebot_config(timeout_seconds=timeout_seconds)
        elif channel == "telegram":
            load_telegram_config(timeout_seconds=timeout_seconds)


def main() -> None:
    configure_stdout()
    args = _parse_args()
    if args.env_file:
        load_env_file(Path(args.env_file), required=Path(args.env_file) != DEFAULT_ENV_FILE)

    documento = args.documento or os.environ.get("ITAU_DOCUMENTO", "").strip()
    password = args.password or os.environ.get("ITAU_PASSWORD", "").strip()
    account_href = args.account_href or os.environ.get("ITAU_ACCOUNT_HREF")

    if not documento:
        raise SystemExit("Falta el documento. Configuralo en .env con ITAU_DOCUMENTO o pasalo por --documento.")
    if not password:
        raise SystemExit("Falta la contraseña. Configurala en .env con ITAU_PASSWORD o pasala por --password.")

    saved_path = run_scrape(
        documento=documento,
        password=password,
        url=args.url or DEFAULT_URL,
        account_href=account_href,
        output_dir=args.output_dir,
        headless=args.headless,
        wait_ms=args.wait_ms,
    )
    if saved_path is None:
        raise SystemExit("No se pudo obtener el JSON actualizado desde Itaú; no se envio ningun mensaje.")

    today = _parse_iso_date(args.today) if args.today else None
    try:
        transactions, source_path, source_label = load_notification_transactions(
            saved_path,
            requested_date=args.date,
        )
        messages = build_notification_messages(
            transactions,
            today=today,
            requested_date=args.date,
            source_path=source_path,
            source_label=source_label,
            include_shared=not args.no_shared,
            force_weekly=args.force_weekly,
            force_fortnight=args.force_fortnight,
        )
    except ValueError as error:
        raise SystemExit(str(error)) from None

    if args.print_message or args.dry_run:
        for kind, message in messages:
            print(f"--- {kind} ---")
            print(message)
            print("")

    if args.dry_run:
        try:
            _validate_delivery_config(args.channel, timeout_seconds=args.timeout)
        except ValueError as error:
            raise SystemExit(str(error)) from None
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
