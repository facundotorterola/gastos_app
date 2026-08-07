from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from gastos_app.scrapper import (
    DEFAULT_LOGIN_ATTEMPTS,
    DEFAULT_MES_ACTUAL_ATTEMPTS,
    DEFAULT_SETTLE_MS,
    _click_when_visible,
    _login,
    main,
)


class _FakeLoginPage:
    """Pagina de login falsa; `submits_needed` simula cuantos clicks se pierden.

    Reproduce la falla real: el click en #vprocesar se hace pero el submit no sale,
    asi que la URL nunca cambia de host.
    """

    LOGIN_URL = "https://www.itau.com.uy/inst/"
    HOME_URL = "https://www.itaulink.com.uy/trx/"

    def __init__(self, *, submits_needed: int = 1, form_visible: bool = True):
        self.submits_needed = submits_needed
        self.form_visible = form_visible
        self.url = self.LOGIN_URL
        self.submits = 0
        self.events: list[tuple] = []

    def locator(self, selector: str):
        self.events.append(("locator", selector))
        return _FakeLoginLocator(self, selector)

    def wait_for_timeout(self, ms: int) -> None:
        self.events.append(("wait_for_timeout", ms))

    def wait_for_url(self, predicate, *, timeout: int) -> None:
        self.events.append(("wait_for_url", timeout))
        if not predicate(self.url):
            raise PlaywrightTimeoutError("la URL no cambio")

    def goto(self, url: str, **kwargs) -> None:
        self.events.append(("goto", url))
        self.url = url


class _FakeLoginLocator:
    def __init__(self, page: _FakeLoginPage, selector: str):
        self.page = page
        self.selector = selector

    def wait_for(self, *, state: str, timeout: int) -> None:
        self.page.events.append(("wait_for", self.selector, state, timeout))
        if self.selector == "#documento" and not self.page.form_visible:
            raise PlaywrightTimeoutError("el formulario no aparecio")

    def fill(self, value: str) -> None:
        self.page.events.append(("fill", self.selector, value))

    def click(self) -> None:
        self.page.events.append(("click", self.selector))
        if self.selector != "#vprocesar":
            return
        self.page.submits += 1
        if self.page.submits >= self.page.submits_needed:
            self.page.url = self.page.HOME_URL


def test_scrapper_main_loads_documento_y_password_desde_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "ITAU_DOCUMENTO=12345678",
                "ITAU_PASSWORD=secreto",
                "ITAU_ACCOUNT_HREF=/cuenta/mock",
            ]
        ),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_run_scrape(**kwargs):
        captured.update(kwargs)
        return Path("/tmp/mock.json")

    monkeypatch.setattr("gastos_app.scrapper.run_scrape", fake_run_scrape)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "scrapper",
            "--env-file",
            str(env_file),
            "--headless",
        ],
    )

    main()

    assert captured["documento"] == "12345678"
    assert captured["password"] == "secreto"
    assert captured["account_href"] == "/cuenta/mock"
    assert captured["headless"] is True


def test_click_when_visible_clicks_link_and_returns_true(capsys):
    events: list[tuple[str, object]] = []

    class _FakeLocator:
        def wait_for(self, *, state: str, timeout: int) -> None:
            events.append(("wait_for", state, timeout))

        def click(self) -> None:
            events.append(("click",))

    class _FakePage:
        def locator(self, selector: str) -> _FakeLocator:
            events.append(("locator", selector))
            return _FakeLocator()

    clicked = _click_when_visible(
        _FakePage(),
        "a#linkMesActual",
        wait_ms=3000,
        success_message="Click OK",
        failure_message="Click fail",
    )

    output = capsys.readouterr().out
    assert clicked is True
    assert events == [
        ("locator", "a#linkMesActual"),
        ("wait_for", "visible", 3000),
        ("locator", "a#linkMesActual"),
        ("click",),
    ]
    assert "Click OK" in output


def test_click_when_visible_espera_settle_ms_entre_visible_y_click():
    events: list[tuple] = []

    class _FakeLocator:
        def wait_for(self, *, state: str, timeout: int) -> None:
            events.append(("wait_for", state, timeout))

        def click(self) -> None:
            events.append(("click",))

    class _FakePage:
        def locator(self, selector: str) -> _FakeLocator:
            events.append(("locator", selector))
            return _FakeLocator()

        def wait_for_timeout(self, ms: int) -> None:
            events.append(("wait_for_timeout", ms))

    clicked = _click_when_visible(
        _FakePage(),
        "a#linkMesActual",
        wait_ms=3000,
        settle_ms=2500,
        success_message="Click OK",
        failure_message="Click fail",
    )

    assert clicked is True
    # La espera tiene que caer despues de que el link es visible y antes del click:
    # es el intervalo en el que Itau bindea el handler que dispara el XHR.
    assert events == [
        ("locator", "a#linkMesActual"),
        ("wait_for", "visible", 3000),
        ("wait_for_timeout", 2500),
        ("locator", "a#linkMesActual"),
        ("click",),
    ]


def test_scrapper_main_pasa_settle_y_reintentos(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("ITAU_DOCUMENTO=1\nITAU_PASSWORD=2\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_run_scrape(**kwargs):
        captured.update(kwargs)
        return Path("/tmp/mock.json")

    monkeypatch.setattr("gastos_app.scrapper.run_scrape", fake_run_scrape)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "scrapper",
            "--env-file",
            str(env_file),
            "--settle-ms",
            "4000",
            "--mes-actual-attempts",
            "5",
            "--login-attempts",
            "4",
        ],
    )

    main()

    assert captured["settle_ms"] == 4000
    assert captured["mes_actual_attempts"] == 5
    assert captured["login_attempts"] == 4


def test_scrapper_main_usa_defaults_de_settle_y_reintentos(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("ITAU_DOCUMENTO=1\nITAU_PASSWORD=2\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_run_scrape(**kwargs):
        captured.update(kwargs)
        return Path("/tmp/mock.json")

    monkeypatch.setattr("gastos_app.scrapper.run_scrape", fake_run_scrape)
    monkeypatch.setattr(sys, "argv", ["scrapper", "--env-file", str(env_file)])

    main()

    # daily_job no pasa estos flags, asi que el cron depende de estos defaults.
    assert captured["settle_ms"] == DEFAULT_SETTLE_MS
    assert captured["mes_actual_attempts"] == DEFAULT_MES_ACTUAL_ATTEMPTS
    assert captured["login_attempts"] == DEFAULT_LOGIN_ATTEMPTS
    assert DEFAULT_SETTLE_MS > 0
    assert DEFAULT_LOGIN_ATTEMPTS > 1


def test_login_espera_settle_ms_antes_de_submitear():
    page = _FakeLoginPage()

    assert (
        _login(
            page,
            url=page.LOGIN_URL,
            documento="12345678",
            password="secreto",
            wait_ms=60000,
            settle_ms=2500,
            attempts=3,
        )
        is True
    )

    # La espera tiene que caer despues de que el form es visible y antes de llenarlo:
    # es el intervalo en el que Itau bindea el handler que submitea.
    assert ("wait_for_timeout", 2500) in page.events
    settle_index = page.events.index(("wait_for_timeout", 2500))
    submit_index = page.events.index(("click", "#vprocesar"))
    visible_index = next(
        i for i, event in enumerate(page.events) if event[0] == "wait_for" and event[1] == "#documento"
    )
    assert visible_index < settle_index < submit_index
    assert page.submits == 1


def test_login_reintenta_cuando_el_submit_no_sale(capsys):
    # El primer click se pierde (es la falla real): recien el segundo redirige.
    page = _FakeLoginPage(submits_needed=2)

    assert (
        _login(
            page,
            url=page.LOGIN_URL,
            documento="1",
            password="2",
            wait_ms=60000,
            settle_ms=0,
            attempts=3,
        )
        is True
    )

    output = capsys.readouterr().out
    assert page.submits == 2
    assert ("goto", page.LOGIN_URL) in page.events
    assert "El login no avanzo en el intento 1/3" in output
    assert "Login OK en el intento 2/3" in output


def test_login_devuelve_false_cuando_nunca_redirige(capsys):
    page = _FakeLoginPage(submits_needed=99)

    assert (
        _login(
            page,
            url=page.LOGIN_URL,
            documento="1",
            password="2",
            wait_ms=60000,
            settle_ms=0,
            attempts=2,
        )
        is False
    )

    assert page.submits == 2
    assert "El login no avanzo en el intento 2/2" in capsys.readouterr().out


def test_login_no_resubmitea_si_ya_esta_logueado():
    page = _FakeLoginPage()
    page.url = _FakeLoginPage.HOME_URL

    assert (
        _login(
            page,
            url=page.LOGIN_URL,
            documento="1",
            password="2",
            wait_ms=60000,
            settle_ms=0,
            attempts=3,
        )
        is True
    )

    assert page.submits == 0
    assert page.events == []


def test_login_reintenta_cuando_el_formulario_no_aparece(capsys):
    page = _FakeLoginPage(form_visible=False)

    assert (
        _login(
            page,
            url=page.LOGIN_URL,
            documento="1",
            password="2",
            wait_ms=60000,
            settle_ms=0,
            attempts=2,
        )
        is False
    )

    output = capsys.readouterr().out
    assert page.submits == 0
    assert "No aparecio el formulario de login en el intento 1/2" in output
