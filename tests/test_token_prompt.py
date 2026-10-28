from __future__ import annotations

import json
from urllib.parse import parse_qs

from gastos_app.notifier_delivery import TelegramConfig
from gastos_app.token_prompt import telegram_token_prompt, wait_for_token

CONFIG = TelegramConfig(bot_token="bot", chat_id="42")


class _Response:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = 200
        self.headers = None

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeTelegram:
    """Responde getUpdates con los lotes dados y registra lo que se mando."""

    def __init__(self, batches):
        self._batches = list(batches)
        self.sent: list[str] = []
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, request, timeout):
        method = request.full_url.rsplit("/", 1)[-1]
        params = {key: values[0] for key, values in parse_qs(request.data.decode("utf-8")).items()}
        self.calls.append((method, params))
        if method == "sendMessage":
            self.sent.append(params["text"])
            return _Response({"ok": True, "result": {"message_id": 1}})
        if params.get("offset") == "-1":
            return _Response({"ok": True, "result": [{"update_id": 10}]})
        result = self._batches.pop(0) if self._batches else []
        return _Response({"ok": True, "result": result})


def _message(update_id, text, chat_id=42):
    return {"update_id": update_id, "message": {"chat": {"id": chat_id}, "text": text}}


def test_wait_for_token_toma_el_codigo_del_chat_del_dueno():
    telegram = _FakeTelegram([[_message(11, "hola"), _message(12, "123456", chat_id=99), _message(13, " 654321 ")]])

    token = wait_for_token(CONFIG, after_update_id=10, deadline=100, opener=telegram, clock=lambda: 0)

    assert token == "654321"
    # Arranca despues del ultimo update conocido y confirma el offset al terminar.
    assert telegram.calls[0][1]["offset"] == "11"
    assert telegram.calls[-1][1]["offset"] == "14"


def test_wait_for_token_devuelve_none_al_vencer_el_plazo():
    times = iter([0, 50, 200])
    telegram = _FakeTelegram([[_message(11, "no es un codigo")]])

    assert wait_for_token(CONFIG, after_update_id=10, deadline=100, opener=telegram, clock=lambda: next(times)) is None


def test_telegram_token_prompt_avisa_y_devuelve_el_codigo():
    telegram = _FakeTelegram([[_message(11, "111222")]])
    ask = telegram_token_prompt(CONFIG, wait_seconds=60, opener=telegram, clock=lambda: 0)

    assert ask(1) == "111222"
    assert "SMS" in telegram.sent[0]


def test_telegram_token_prompt_pide_otro_en_el_reintento():
    telegram = _FakeTelegram([[_message(11, "333444")]])
    ask = telegram_token_prompt(CONFIG, wait_seconds=60, opener=telegram, clock=lambda: 0)

    ask(2)
    assert "no anduvo" in telegram.sent[0]
