from __future__ import annotations

import json
import sys
from email.message import Message

from gastos_app.notifier_delivery import (
    CallMeBotConfig,
    TelegramConfig,
    build_callmebot_url,
    build_telegram_request,
    deliver_message,
    main,
    send_telegram_message,
    send_whatsapp_message,
)


class _FakeResponse:
    def __init__(self, body: str, status: int = 200):
        self._body = body.encode("utf-8")
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = "application/json; charset=utf-8"

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def test_build_callmebot_url_encodes_message_and_phone():
    config = CallMeBotConfig(phone="+59812345678", apikey="secret")

    url = build_callmebot_url("Hola\nResumen del dia", config)

    assert url.startswith("https://api.callmebot.com/whatsapp.php?")
    assert "phone=%2B59812345678" in url
    assert "text=Hola%0AResumen+del+dia" in url
    assert "apikey=secret" in url


def test_send_whatsapp_message_calls_callmebot_endpoint():
    config = CallMeBotConfig(phone="+59812345678", apikey="secret", timeout_seconds=12.0)
    captured: dict[str, object] = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        captured["method"] = request.get_method()
        return _FakeResponse("Message queued")

    result = send_whatsapp_message("Resumen listo", config, opener=fake_urlopen)

    assert result.channel == "whatsapp"
    assert result.status_code == 200
    assert result.response_body == "Message queued"
    assert captured["method"] == "GET"
    assert captured["timeout"] == 12.0
    assert "text=Resumen+listo" in str(captured["url"])


def test_build_telegram_request_posts_form_payload():
    config = TelegramConfig(bot_token="bot-token", chat_id="123456")

    request = build_telegram_request("Resumen listo", config)

    assert request.full_url == "https://api.telegram.org/botbot-token/sendMessage"
    assert request.get_method() == "POST"
    assert request.data == b"chat_id=123456&text=Resumen+listo"


def test_send_telegram_message_uses_bot_api():
    config = TelegramConfig(bot_token="bot-token", chat_id="123456", timeout_seconds=8.0)
    captured: dict[str, object] = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        captured["data"] = request.data
        return _FakeResponse(json.dumps({"ok": True}))

    result = send_telegram_message("Resumen listo", config, opener=fake_urlopen)

    assert result.channel == "telegram"
    assert result.status_code == 200
    assert result.response_body == '{"ok": true}'
    assert captured["url"] == "https://api.telegram.org/botbot-token/sendMessage"
    assert captured["timeout"] == 8.0
    assert captured["data"] == b"chat_id=123456&text=Resumen+listo"


def test_deliver_message_sends_to_requested_channels(monkeypatch):
    sent: list[tuple[str, str]] = []

    monkeypatch.setenv("CALLMEBOT_PHONE", "+59812345678")
    monkeypatch.setenv("CALLMEBOT_APIKEY", "secret")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")

    monkeypatch.setattr(
        "gastos_app.notifier_delivery.send_whatsapp_message",
        lambda message, config: sent.append(("whatsapp", message)) or _FakeResponseResult("whatsapp"),
    )
    monkeypatch.setattr(
        "gastos_app.notifier_delivery.send_telegram_message",
        lambda message, config: sent.append(("telegram", message)) or _FakeResponseResult("telegram"),
    )

    results = deliver_message("Resumen listo", ["whatsapp", "telegram"], timeout_seconds=10.0)

    assert sent == [("whatsapp", "Resumen listo"), ("telegram", "Resumen listo")]
    assert [result.channel for result in results] == ["whatsapp", "telegram"]


def test_main_supports_dry_run_for_both_channels(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "CALLMEBOT_PHONE=+59812345678",
                "CALLMEBOT_APIKEY=secret",
                "TELEGRAM_BOT_TOKEN=bot-token",
                "TELEGRAM_CHAT_ID=123456",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "gastos_app.notifier_delivery.load_notification_transactions",
        lambda source, requested_date=None: ([], None, "Itaú"),
    )
    monkeypatch.setattr(
        "gastos_app.notifier_delivery.build_notification_messages",
        lambda *args, **kwargs: [("daily", "Resumen generado")],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "notifier-delivery",
            "--env-file",
            str(env_file),
            "--channel",
            "whatsapp",
            "--channel",
            "telegram",
            "--dry-run",
        ],
    )

    main()
    output = capsys.readouterr().out

    assert "Resumen generado" in output
    assert "Dry run OK para: whatsapp, telegram" in output


def test_main_con_text_envia_el_literal_sin_leer_movimientos(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("TELEGRAM_BOT_TOKEN=bot-token\nTELEGRAM_CHAT_ID=123456\n", encoding="utf-8")
    enviados: list[tuple[str, list[str]]] = []

    def _boom(*args, **kwargs):
        raise AssertionError("un aviso de error no puede depender de leer los movimientos")

    monkeypatch.setattr("gastos_app.notifier_delivery.load_notification_transactions", _boom)
    monkeypatch.setattr(
        "gastos_app.notifier_delivery.deliver_message",
        lambda message, channels, timeout_seconds: enviados.append((message, channels))
        or [_FakeResponseResult("telegram")],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "notifier-delivery",
            "--env-file",
            str(env_file),
            "--channel",
            "telegram",
            "--text",
            "GastosApp: la corrida fallo (exit 1)",
        ],
    )

    main()

    assert enviados == [("GastosApp: la corrida fallo (exit 1)", ["telegram"])]
    assert "telegram: enviado (200)" in capsys.readouterr().out


def test_main_con_text_file_envia_el_multilinea_completo(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("TELEGRAM_BOT_TOKEN=bot-token\nTELEGRAM_CHAT_ID=123456\n", encoding="utf-8")
    aviso = tmp_path / "aviso.txt"
    # Con BOM y salto final, que es exactamente como lo escribe Set-Content de PowerShell.
    aviso.write_text("GastosApp: fallo (exit 1)\n\nEl login no avanzo 3/3\n", encoding="utf-8-sig")
    enviados: list[tuple[str, list[str]]] = []

    monkeypatch.setattr(
        "gastos_app.notifier_delivery.deliver_message",
        lambda message, channels, timeout_seconds: enviados.append((message, channels))
        or [_FakeResponseResult("telegram")],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "notifier-delivery",
            "--env-file",
            str(env_file),
            "--channel",
            "telegram",
            "--text-file",
            str(aviso),
        ],
    )

    main()

    # El mensaje tiene que llegar entero: el bug era que PowerShell lo partia en args.
    assert enviados == [("GastosApp: fallo (exit 1)\n\nEl login no avanzo 3/3", ["telegram"])]
    assert "telegram: enviado (200)" in capsys.readouterr().out


class _FakeResponseResult:
    def __init__(self, channel: str):
        self.channel = channel
        self.status_code = 200
        self.response_body = "ok"
