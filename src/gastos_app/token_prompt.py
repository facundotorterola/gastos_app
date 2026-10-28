"""Pide por Telegram el codigo (SMS o iToken) que Itau exige en el "inicio seguro".

El codigo no se genera ni se lee solo: es el segundo factor del banco. El bot te
avisa, respondes con los 6 digitos que te llegaron por SMS (o los del iToken) y el
scraper los toma de `getUpdates` y los carga en la pagina.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from gastos_app.notifier_delivery import TelegramConfig, send_telegram_message

TOKEN_PATTERN = re.compile(r"^\s*(\d{6})\s*$")
DEFAULT_TOKEN_WAIT_SECONDS = 5 * 60
LONG_POLL_SECONDS = 25

TokenPrompt = Callable[[int], Optional[str]]


def _telegram_call(
    config: TelegramConfig,
    method: str,
    params: dict[str, Any],
    *,
    timeout: float,
    opener: Callable[..., Any] = urlopen,
) -> Any:
    request = Request(
        f"https://api.telegram.org/bot{config.bot_token}/{method}",
        data=urlencode(params).encode("utf-8"),
        headers={"content-type": "application/x-www-form-urlencoded; charset=UTF-8"},
        method="POST",
    )
    with opener(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram {method} fallo: {payload.get('description')}")
    return payload["result"]


def latest_update_id(config: TelegramConfig, *, opener: Callable[..., Any] = urlopen) -> int:
    """El ultimo update ya recibido, para no tomar un codigo viejo como respuesta."""
    updates = _telegram_call(config, "getUpdates", {"offset": -1, "timeout": 0}, timeout=15, opener=opener)
    return max((update["update_id"] for update in updates), default=0)


def wait_for_token(
    config: TelegramConfig,
    *,
    after_update_id: int,
    deadline: float,
    opener: Callable[..., Any] = urlopen,
    clock: Callable[[], float] = time.monotonic,
) -> Optional[str]:
    """Espera un mensaje de 6 digitos en el chat configurado hasta `deadline`.

    Solo cuenta lo que llega del chat del dueno: el bot puede estar en otros chats
    y nadie mas tiene que poder meter un codigo.
    """
    offset = after_update_id + 1
    while True:
        remaining = deadline - clock()
        if remaining <= 0:
            return None
        poll = max(1, min(LONG_POLL_SECONDS, int(remaining)))
        updates = _telegram_call(
            config,
            "getUpdates",
            {"offset": offset, "timeout": poll, "allowed_updates": '["message"]'},
            timeout=poll + 10,
            opener=opener,
        )
        for update in updates:
            offset = max(offset, update["update_id"] + 1)
            message = update.get("message") or {}
            if str((message.get("chat") or {}).get("id")) != str(config.chat_id):
                continue
            match = TOKEN_PATTERN.match(message.get("text") or "")
            if match:
                # Se confirma el offset para que el codigo no vuelva en la proxima corrida.
                _telegram_call(config, "getUpdates", {"offset": offset, "timeout": 0}, timeout=15, opener=opener)
                return match.group(1)


def telegram_token_prompt(
    config: TelegramConfig,
    *,
    token_type: str = "sms",
    wait_seconds: int = DEFAULT_TOKEN_WAIT_SECONDS,
    opener: Callable[..., Any] = urlopen,
    clock: Callable[[], float] = time.monotonic,
) -> TokenPrompt:
    def ask(attempt: int) -> Optional[str]:
        after = latest_update_id(config, opener=opener)
        minutes = max(wait_seconds // 60, 1)
        if attempt > 1:
            text = "❌ Ese código no anduvo. Revisalo y mandámelo de nuevo."
        elif token_type == "sms":
            text = (
                "🔐 Itaú pide un código para entrar y te lo acaba de mandar por SMS.\n"
                f"Respondeme acá con los 6 dígitos (tenés {minutes} min)."
            )
        else:
            text = (
                "🔐 Itaú pide el iToken para entrar.\n"
                f"Abrí la app de Itaú y respondeme acá con los 6 dígitos (tenés {minutes} min)."
            )
        send_telegram_message(text, config, opener=opener)
        print(f"Pedi el codigo ({token_type}) por Telegram (intento {attempt}); espero hasta {minutes} minutos.")
        return wait_for_token(config, after_update_id=after, deadline=clock() + wait_seconds, opener=opener, clock=clock)

    return ask


def telegram_token_prompt_from_env(token_type: str = "sms") -> Optional[TokenPrompt]:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        return None
    return telegram_token_prompt(TelegramConfig(bot_token=bot_token, chat_id=chat_id), token_type=token_type)
