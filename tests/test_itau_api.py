from __future__ import annotations

from argparse import Namespace
from pathlib import Path

from gastos_app.itau_api import (
    ItauRequestConfig,
    build_itau_headers,
    extract_balance,
    load_itau_request_config,
    load_env_file,
    normalize_raw_payload,
)


def test_normalize_raw_payload_keeps_non_form_encoded_body():
    raw_payload = "0:URGP:39642e93c16886a739fe5f8399406d3c86fd12de098a543c66bfd225"

    assert normalize_raw_payload(raw_payload) == raw_payload


def test_extract_balance_prefers_itau_statement_path():
    payload = {
        "saldoFinal": 1.0,
        "itaulink_msg": {
            "data": {
                "movimientosMesActual": {
                    "saldoFinal": 53337.49,
                }
            }
        },
    }

    assert extract_balance(payload) == 53337.49


def test_build_itau_headers_includes_security_headers():
    config = ItauRequestConfig(
        url="https://www.itaulink.com.uy/trx/api/mock",
        raw_payload="0:URGP:123",
        cookie="cookie=value",
        csrf_token="csrf-token",
        referer="https://www.itaulink.com.uy/trx/cuentas/mock",
        origin="https://www.itaulink.com.uy",
    )

    headers = build_itau_headers(config)

    assert headers["cookie"] == "cookie=value"
    assert headers["x-csrf-token"] == "csrf-token"
    assert headers["x-requested-with"] == "XMLHttpRequest"
    assert headers["referer"] == "https://www.itaulink.com.uy/trx/cuentas/mock"


def test_load_itau_request_config_reads_env(monkeypatch):
    monkeypatch.setenv("ITAU_BALANCE_URL", "https://www.itaulink.com.uy/trx/api/mock")
    monkeypatch.setenv("ITAU_BALANCE_PAYLOAD", "0:URGP:123")
    monkeypatch.setenv("ITAU_COOKIE", "cookie=value")
    monkeypatch.setenv("ITAU_CSRF_TOKEN", "csrf-token")

    args = Namespace(
        env_file=None,
        url=None,
        payload=None,
        timeout=15.0,
        save_response=None,
        save_to_notifier_data=False,
        print_json=False,
        check_config=False,
    )
    config = load_itau_request_config(args)

    assert config.url == "https://www.itaulink.com.uy/trx/api/mock"
    assert config.raw_payload == "0:URGP:123"
    assert config.origin == "https://www.itaulink.com.uy"


def test_load_env_file_supports_export_syntax(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        '\n'.join(
            [
                'export ITAU_BALANCE_URL="https://www.itaulink.com.uy/trx/api/mock"',
                'export ITAU_BALANCE_PAYLOAD="0:URGP:123"',
                'export ITAU_COOKIE="cookie=value"',
                'export ITAU_CSRF_TOKEN="csrf-token"',
            ]
        ),
        encoding="utf-8",
    )
    for key in ("ITAU_BALANCE_URL", "ITAU_BALANCE_PAYLOAD", "ITAU_COOKIE", "ITAU_CSRF_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    load_env_file(env_file)

    args = Namespace(
        env_file=Path(env_file),
        url=None,
        payload=None,
        timeout=15.0,
        save_response=None,
        save_to_notifier_data=False,
        print_json=False,
        check_config=False,
    )
    config = load_itau_request_config(args)

    assert config.url == "https://www.itaulink.com.uy/trx/api/mock"
    assert config.raw_payload == "0:URGP:123"
    assert config.cookie == "cookie=value"
