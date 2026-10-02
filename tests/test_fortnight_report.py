from dataclasses import replace
from datetime import date

import pytest

from gastos_app.models import NormalizedTransaction
from gastos_app.notifier import (
    build_fortnight_digest,
    build_notification_messages,
    fortnight_range,
    is_fortnight_report_day,
    previous_fortnight_range,
    render_fortnight_report_image,
)
from gastos_app.notifier_delivery import (
    TelegramConfig,
    build_telegram_photo_request,
)


def _transaction(description, amount, category, day, movement_type="expense", transfer_group=None):
    return NormalizedTransaction(
        date=f"2026-08-{day:02d}",
        description=description,
        amount=amount,
        currency="UYU",
        type=movement_type,
        category=category,
        source="itau_api",
        raw_description=description,
        source_file="test.json",
        account_id="itau_account",
        document_type="itau_movimientos_mes_actual",
        reference=None,
        confidence=0.92,
        needs_review=False,
        transfer_group=transfer_group,
    )


FORTNIGHT = [
    _transaction("COMPRA ACSAAL138570", -40000.0, "alquiler", 5),
    _transaction("COMPRA FROG", -6000.0, "supermercado", 7),
    _transaction("COMPRA DLO*PedidosY", -4000.0, "delivery", 9),
    _transaction("REDIVA 19210FROG", 400.0, "supermercado", 10, "income", "refund"),
    _transaction("DEB. VARIOS VISA-ILINK", -20000.0, "card_payment", 11),
    # Fuera de la quincena: no tiene que entrar en ningun total.
    _transaction("COMPRA FROG", -99999.0, "supermercado", 20),
]


# --- calendario ------------------------------------------------------------


def test_report_days_are_the_1st_and_the_16th():
    assert is_fortnight_report_day(date(2026, 8, 1))
    assert is_fortnight_report_day(date(2026, 8, 16))
    assert not is_fortnight_report_day(date(2026, 8, 15))
    assert not is_fortnight_report_day(date(2026, 8, 17))


def test_the_16th_reports_the_first_half_of_the_month():
    assert fortnight_range(date(2026, 8, 16)) == (date(2026, 8, 1), date(2026, 8, 15))


def test_the_1st_reports_the_second_half_of_the_previous_month():
    assert fortnight_range(date(2026, 9, 1)) == (date(2026, 8, 16), date(2026, 8, 31))


def test_january_1st_crosses_the_year():
    assert fortnight_range(date(2026, 1, 1)) == (date(2025, 12, 16), date(2025, 12, 31))


def test_february_second_half_ends_on_the_real_last_day():
    assert fortnight_range(date(2026, 3, 1)) == (date(2026, 2, 16), date(2026, 2, 28))
    assert fortnight_range(date(2024, 3, 1)) == (date(2024, 2, 16), date(2024, 2, 29))


@pytest.mark.parametrize("day", range(1, 29))
def test_a_fortnight_never_crosses_months(day):
    """La razon de elegir quincenas naturales: Itaú solo devuelve el mes en
    curso, y un periodo que cruza de mes puede quedarse sin snapshot."""
    start, end = fortnight_range(date(2026, 8, day))
    assert (start.year, start.month) == (end.year, end.month)


def test_the_current_fortnight_is_never_reported():
    """Un periodo abierto todavia puede sumar movimientos."""
    start, end = fortnight_range(date(2026, 8, 20))
    assert end < date(2026, 8, 20)


# --- contenido -------------------------------------------------------------


def _digest(transactions=None, **kwargs):
    return build_fortnight_digest(
        transactions if transactions is not None else FORTNIGHT,
        fortnight=(date(2026, 8, 1), date(2026, 8, 15)),
        **kwargs,
    )


def _category_lines(message):
    """Solo las barras de la seccion CATEGORIAS: el informe tiene otras."""
    section = message.split("🧾 CATEGORÍAS")[1].split(chr(10) * 2)[0]
    return [line for line in section.splitlines() if line.startswith(("▓", "░"))]


def test_categories_are_ranked_high_to_low_with_their_share():
    message = _digest()
    categories = _category_lines(message)

    assert "Alquiler $40.000 · 80,6%" in categories[0]
    assert "Supermercado $5.600 · 11,3%" in categories[1]
    assert "Delivery $4.000 · 8,1%" in categories[2]

    shares = [float(line.split("· ")[-1].rstrip("%").replace(",", ".")) for line in categories]
    assert shares == sorted(shares, reverse=True)


def test_shares_add_up_to_one_hundred():
    shares = [
        float(line.split("· ")[-1].rstrip("%").replace(",", "."))
        for line in _category_lines(_digest())
    ]
    assert sum(shares) == pytest.approx(100.0, abs=0.2)


def test_movements_are_ranked_high_to_low_with_their_share():
    message = _digest()
    movements = message.split("MÁS PESADOS")[1].splitlines()[1:]
    assert "Acsaal $40.000 · 80,6%" in movements[0]
    assert "Frog $6.000 · 12,1%" in movements[1]


def test_only_the_period_is_counted():
    message = _digest()
    assert "$99.999" not in message
    assert "$50.000" not in message


def test_refund_is_netted_and_announced():
    message = _digest()
    # 6000 de supermercado menos 400 de devolucion.
    assert "Supermercado $5.600" in message
    assert "↩️ Devoluciones $400" in message


def test_card_payment_is_reported_apart_and_not_in_the_total():
    message = _digest()
    # 40.000 + 6.000 + 4.000 menos los 400 de devolucion; la tarjeta queda afuera.
    assert "💸 $49.600" in message
    assert "Internos (no cuentan como gasto)" in message
    assert "Pago de tarjeta $20.000" in message


def test_comparison_with_the_same_half_of_the_previous_month():
    previous = [
        replace(_transaction("COMPRA FROG", -25000.0, "supermercado", 20), date="2026-07-10"),
        # La segunda quincena de julio no entra: no es la misma mitad del mes.
        replace(_transaction("COMPRA DISCO", -9000.0, "supermercado", 20), date="2026-07-20"),
    ]
    message = build_fortnight_digest(
        FORTNIGHT,
        fortnight=(date(2026, 8, 1), date(2026, 8, 15)),
        previous_transactions=previous,
    )
    assert "+98% vs 1 al 15 de julio ($25.000)" in message


def test_previous_fortnight_range_is_the_same_half_of_the_previous_month():
    assert previous_fortnight_range(date(2026, 10, 1)) == (date(2026, 9, 1), date(2026, 9, 15))
    assert previous_fortnight_range(date(2026, 9, 16)) == (date(2026, 8, 16), date(2026, 8, 31))
    assert previous_fortnight_range(date(2026, 3, 16)) == (date(2026, 2, 16), date(2026, 2, 28))
    assert previous_fortnight_range(date(2026, 1, 1)) == (date(2025, 12, 1), date(2025, 12, 15))


def test_empty_fortnight_produces_no_message():
    assert build_fortnight_digest([], fortnight=(date(2026, 8, 1), date(2026, 8, 15))) is None


def test_empty_fortnight_still_warns_about_missing_data():
    message = build_fortnight_digest(
        [], fortnight=(date(2026, 8, 1), date(2026, 8, 15)), notes=["Faltan datos de julio 2026."]
    )
    assert "Faltan datos de julio 2026." in message


# --- imagen ----------------------------------------------------------------


def test_image_is_rendered_for_the_period(tmp_path):
    output = tmp_path / "quincena.png"
    result = render_fortnight_report_image(
        FORTNIGHT, output, fortnight=(date(2026, 8, 1), date(2026, 8, 15))
    )
    assert result == output
    assert output.exists() and output.stat().st_size > 0

    from PIL import Image

    with Image.open(output) as image:
        assert image.width == 1080
        assert image.height > 400


def test_no_image_without_movements(tmp_path):
    assert render_fortnight_report_image([], tmp_path / "x.png", fortnight=(date(2026, 8, 1), date(2026, 8, 15))) is None


# --- envio -----------------------------------------------------------------


def test_telegram_photo_request_is_multipart_with_the_file(tmp_path):
    image = tmp_path / "quincena.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    config = TelegramConfig(bot_token="TOKEN", chat_id="42")

    request = build_telegram_photo_request(image, "📊 QUINCENA · 1 al 15 de agosto", config)

    assert request.full_url.endswith("/botTOKEN/sendPhoto")
    assert request.headers["Content-type"].startswith("multipart/form-data; boundary=")
    body = request.data
    assert b'name="chat_id"' in body and b"42" in body
    assert b'name="photo"; filename="quincena.png"' in body
    assert b"\x89PNG" in body
    assert "QUINCENA".encode("utf-8") in body


def test_fortnight_message_is_scheduled_on_report_days(monkeypatch):
    monkeypatch.setattr(
        "gastos_app.notifier.load_range_transactions", lambda start, end: (FORTNIGHT, [])
    )
    monkeypatch.setattr(
        "gastos_app.notifier.render_fortnight_report_image", lambda *a, **k: None
    )

    on_day = build_notification_messages(FORTNIGHT, today=date(2026, 8, 16), include_shared=False)
    off_day = build_notification_messages(FORTNIGHT, today=date(2026, 8, 17), include_shared=False)

    assert "fortnight" in [kind for kind, _ in on_day]
    assert "fortnight" not in [kind for kind, _ in off_day]


def test_outgoing_message_still_unpacks_as_a_pair(monkeypatch):
    """El resto del codigo trataba los mensajes como tuplas `(kind, texto)`."""
    monkeypatch.setattr(
        "gastos_app.notifier.load_range_transactions", lambda start, end: (FORTNIGHT, [])
    )
    monkeypatch.setattr(
        "gastos_app.notifier.render_fortnight_report_image", lambda *a, **k: None
    )
    messages = build_notification_messages(FORTNIGHT, today=date(2026, 8, 16), include_shared=False)

    kinds = [kind for kind, _ in messages]
    assert kinds == list(dict(messages))


def test_filtering_by_kind_keeps_the_attached_image(tmp_path):
    """`--only fortnight` rearmaba `(kind, texto)` y perdia el adjunto, asi que
    el informe salia sin la imagen."""
    from gastos_app.notifier import OutgoingMessage

    image = tmp_path / "quincena.png"
    image.write_bytes(b"fake")
    messages = [
        OutgoingMessage("daily", "resumen"),
        OutgoingMessage("fortnight", "informe", image),
    ]

    selected = [item for item in messages if tuple(item)[0] == "fortnight"]

    assert len(selected) == 1
    assert selected[0].image_path == image


def test_photo_is_sent_before_the_text(tmp_path, monkeypatch):
    from gastos_app import notifier_delivery
    from gastos_app.notifier import OutgoingMessage

    image = tmp_path / "quincena.png"
    image.write_bytes(b"fake")
    sent: list[str] = []

    monkeypatch.setattr(
        notifier_delivery, "load_telegram_config",
        lambda **kwargs: TelegramConfig(bot_token="T", chat_id="1"),
    )
    monkeypatch.setattr(
        notifier_delivery, "send_telegram_photo",
        lambda *a, **k: sent.append("photo")
        or notifier_delivery.DeliveryResult("telegram", 200, "{}"),
    )
    monkeypatch.setattr(
        notifier_delivery, "deliver_message",
        lambda *a, **k: sent.append("text")
        or [notifier_delivery.DeliveryResult("telegram", 200, "{}")],
    )

    results, warnings = notifier_delivery.deliver_notification_messages(
        [OutgoingMessage("fortnight", "📊 QUINCENA · 1 al 15", image)],
        ["telegram"],
        timeout_seconds=1.0,
    )

    assert sent == ["photo", "text"]
    assert len(results) == 2
    assert not warnings


def test_a_failing_photo_does_not_stop_the_text(tmp_path, monkeypatch):
    from gastos_app import notifier_delivery
    from gastos_app.notifier import OutgoingMessage

    image = tmp_path / "quincena.png"
    image.write_bytes(b"fake")

    def _boom(*args, **kwargs):
        raise OSError("telegram caido")

    monkeypatch.setattr(
        notifier_delivery, "load_telegram_config",
        lambda **kwargs: TelegramConfig(bot_token="T", chat_id="1"),
    )
    monkeypatch.setattr(notifier_delivery, "send_telegram_photo", _boom)
    monkeypatch.setattr(
        notifier_delivery, "deliver_message",
        lambda *a, **k: [notifier_delivery.DeliveryResult("telegram", 200, "{}")],
    )

    results, warnings = notifier_delivery.deliver_notification_messages(
        [OutgoingMessage("fortnight", "informe", image)], ["telegram"], timeout_seconds=1.0
    )

    assert len(results) == 1
    assert any("imagen" in warning for warning in warnings)
