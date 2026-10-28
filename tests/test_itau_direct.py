from __future__ import annotations

import json

from gastos_app.itau_direct import (
    XhrHeaderRecorder,
    account_movements_request,
    fetch_account_movements,
    fetch_card_payload,
    latest_card_endpoint,
)

HOME = "https://www.itaulink.com.uy/trx/home"
ACCOUNT_HREF = "/trx/cuentas/1/abc123"
CARD_ENDPOINT = "/trx/tarjetas/credito/card99/movimientos_actuales/00000000"


class _FakeRequestEvent:
    def __init__(self, url, resource_type="xhr", headers=None):
        self.url = url
        self.resource_type = resource_type
        self.headers = headers or {}


class _FakeResponse:
    def __init__(self, status=200, payload=None, body_is_json=True):
        self.status = status
        self.ok = 200 <= status < 300
        self._payload = payload
        self._body_is_json = body_is_json

    def json(self):
        if not self._body_is_json:
            raise ValueError("no es JSON")
        return self._payload


class _FakeApi:
    def __init__(self, responses):
        self._responses = responses
        self.calls = []

    def post(self, url, data, headers, timeout):
        self.calls.append((url, data, headers))
        return self._responses.get(url, _FakeResponse(status=404))


class _FakePage:
    def __init__(self, responses):
        self.url = HOME
        self.request = _FakeApi(responses)

    def wait_for_timeout(self, ms):
        pass


def test_account_movements_request_arma_url_y_cuerpo_desde_el_href():
    assert account_movements_request(ACCOUNT_HREF + "/") == (
        "/trx/cuentas/1/abc123/mesActual",
        "0:URGP:abc123",
    )


def test_recorder_solo_toma_headers_de_xhr_a_itaulink():
    recorder = XhrHeaderRecorder()
    recorder(_FakeRequestEvent("https://otro.com/trx/x", headers={"x-csrf-token": "malo"}))
    recorder(_FakeRequestEvent(HOME, resource_type="document", headers={"x-csrf-token": "malo"}))
    recorder(_FakeRequestEvent("https://www.itaulink.com.uy/trx/millasVolar", headers={"x-csrf-token": "bueno"}))

    assert recorder.wait(_FakePage({}), timeout_ms=0) == {"x-csrf-token": "bueno"}


def test_fetch_account_movements_manda_el_csrf_y_devuelve_el_json():
    payload = {"itaulink_msg": {"data": {"movimientosMesActual": {"movimientos": []}}}}
    page = _FakePage({"https://www.itaulink.com.uy/trx/cuentas/1/abc123/mesActual": _FakeResponse(payload=payload)})

    result, url = fetch_account_movements(
        page, ACCOUNT_HREF, {"x-csrf-token": "tok"}, timeout_ms=1000, accept=lambda p: p
    )

    assert result == payload
    assert url.endswith("/mesActual")
    _, body, headers = page.request.calls[0]
    assert body == "0:URGP:abc123"
    assert headers["x-csrf-token"] == "tok"


def test_fetch_account_movements_devuelve_none_si_la_sesion_responde_html():
    page = _FakePage(
        {"https://www.itaulink.com.uy/trx/cuentas/1/abc123/mesActual": _FakeResponse(body_is_json=False)}
    )

    result, _ = fetch_account_movements(page, ACCOUNT_HREF, {}, timeout_ms=1000, accept=lambda p: p)

    assert result is None


def test_fetch_card_payload_actualiza_y_pide_los_movimientos():
    payload = {"movimientos": [1]}
    page = _FakePage(
        {
            "https://www.itaulink.com.uy/trx/tarjetas/credito/card99/actualizar": _FakeResponse(payload={}),
            "https://www.itaulink.com.uy" + CARD_ENDPOINT: _FakeResponse(payload=payload),
        }
    )

    result = fetch_card_payload(page, CARD_ENDPOINT, {}, timeout_ms=1000, accept=lambda p: bool(p))

    assert result == payload
    assert [call[1] for call in page.request.calls] == ["card99", "{}"]


def test_latest_card_endpoint_usa_la_ultima_corrida_con_endpoint(tmp_path):
    (tmp_path / "tarjeta-2026-10-01.json").write_text(json.dumps({"endpoint": "/viejo/movimientos_actuales/0"}))
    (tmp_path / "tarjeta-2026-10-15.json").write_text(json.dumps({"endpoint": CARD_ENDPOINT}))
    (tmp_path / "tarjeta-2026-10-20.json").write_text(json.dumps({"rows": []}))

    assert latest_card_endpoint(tmp_path) == CARD_ENDPOINT


def test_latest_card_endpoint_sin_corridas_previas(tmp_path):
    assert latest_card_endpoint(tmp_path) is None
