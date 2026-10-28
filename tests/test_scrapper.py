from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from gastos_app.scrapper import (
    DEFAULT_LOGIN_ATTEMPTS,
    DEFAULT_MES_ACTUAL_ATTEMPTS,
    DEFAULT_MODAL_CLOSE_TIMEOUT_MS,
    DEFAULT_SETTLE_MS,
    PROMO_MODAL_BACKDROP_SELECTOR,
    PROMO_MODAL_CLOSE_SELECTORS,
    PROMO_MODAL_SELECTOR,
    _click_when_visible,
    _close_promo_modal,
    _login,
    _register_promo_modal_handler,
    main,
)


class _FakeLoginPage:
    """Pagina de login falsa; `submits_needed` simula cuantos clicks se pierden.

    Reproduce la falla real: el click en #vprocesar se hace pero el submit no sale,
    asi que la URL nunca cambia de host.
    """

    LOGIN_URL = "https://www.itau.com.uy/inst/"
    HOME_URL = "https://www.itaulink.com.uy/trx/"

    def __init__(
        self,
        *,
        submits_needed: int = 1,
        form_visible: bool = True,
        stall_wait_for_url: bool = False,
    ):
        self.submits_needed = submits_needed
        self.form_visible = form_visible
        # Simula la home lenta de itaulink: el redirect ya paso pero el wait explota
        # igual porque lo que no termina es la carga de la pagina, no la navegacion.
        self.stall_wait_for_url = stall_wait_for_url
        self.url = self.LOGIN_URL
        self.submits = 0
        self.events: list[tuple] = []

    def locator(self, selector: str):
        self.events.append(("locator", selector))
        return _FakeLoginLocator(self, selector)

    def wait_for_timeout(self, ms: int) -> None:
        self.events.append(("wait_for_timeout", ms))

    def wait_for_url(self, predicate, *, timeout: int, wait_until: str = "load") -> None:
        self.events.append(("wait_for_url", timeout, wait_until))
        if self.stall_wait_for_url or not predicate(self.url):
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
    # El chequeo del modal cae entre "el link es visible" y el click: es gratis
    # cuando no hay modal y evita quemar el timeout del click contra el backdrop.
    assert events == [
        ("locator", "a#linkMesActual"),
        ("wait_for", "visible", 3000),
        ("locator", PROMO_MODAL_SELECTOR),
        ("locator", PROMO_MODAL_BACKDROP_SELECTOR),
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
    # es el intervalo en el que Itau bindea el handler que dispara el XHR. El chequeo
    # del modal va despues del settle, que es cuando el modal ya tuvo tiempo de salir.
    assert events == [
        ("locator", "a#linkMesActual"),
        ("wait_for", "visible", 3000),
        ("wait_for_timeout", 2500),
        ("locator", PROMO_MODAL_SELECTOR),
        ("locator", PROMO_MODAL_BACKDROP_SELECTOR),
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


def test_login_acepta_el_redirect_aunque_el_wait_haya_expirado(capsys):
    # La falla que dejo sin corrida al 12, 14 y 16 de setiembre: el POST a doLogin
    # salio y devolvio 302, pero el wait se colgo esperando el `load` de la home
    # (trackers) y expiro con la sesion ya abierta. Volver al form tiraba una sesion
    # buena y repetia lo mismo hasta agotar los intentos.
    page = _FakeLoginPage(stall_wait_for_url=True)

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
    assert page.submits == 1
    assert ("goto", page.LOGIN_URL) not in page.events
    assert "El login redirigio tarde en el intento 1/3" in output


def test_login_espera_el_redirect_sin_esperar_la_carga_completa():
    # `load` es justo lo que no podemos esperar: los trackers de la home lo estiran
    # mas alla del presupuesto del intento.
    page = _FakeLoginPage()

    _login(
        page,
        url=page.LOGIN_URL,
        documento="1",
        password="2",
        wait_ms=60000,
        settle_ms=0,
        attempts=3,
    )

    waits = [event for event in page.events if event[0] == "wait_for_url"]
    assert waits == [("wait_for_url", 20000, "commit")]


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


MODAL = PROMO_MODAL_SELECTOR
BACKDROP = PROMO_MODAL_BACKDROP_SELECTOR
CLOSE_SPAN, CLOSE_BUTTON = PROMO_MODAL_CLOSE_SELECTORS
# Un cierre real se lleva el modal, el backdrop y los botones de cierre con el.
WHOLE_MODAL = {MODAL, BACKDROP, CLOSE_SPAN, CLOSE_BUTTON}


class _FakeModalLocator:
    def __init__(self, page: "_FakeModalPage", selector: str):
        self.page = page
        self.selector = selector

    @property
    def first(self) -> "_FakeModalLocator":
        return self

    def is_visible(self) -> bool:
        return self.selector in self.page.visible

    def click(self, **kwargs) -> None:
        self.page.events.append(("click", self.selector, kwargs))
        if self.selector in self.page.unclickable:
            raise PlaywrightTimeoutError(f"no pude clickear {self.selector}")
        self.page.visible -= self.page.closes.get(self.selector, set())


class _FakeModalPage:
    """Pagina con un modal promocional encima.

    `visible` son los selectores presentes; `closes` dice que se oculta al clickear
    cada uno. La distincion importa: el caso real no es que el click falle, es que se
    haga sobre el elemento equivocado y no dispare nada.
    """

    def __init__(
        self,
        *,
        visible,
        closes=None,
        unclickable=None,
        escape_closes: bool = False,
    ):
        self.visible = set(visible)
        self.closes = closes or {}
        self.unclickable = unclickable or set()
        self.escape_closes = escape_closes
        self.events: list[tuple] = []
        self.handlers: list[tuple] = []
        self.keyboard = self

    def locator(self, selector: str) -> _FakeModalLocator:
        return _FakeModalLocator(self, selector)

    def press(self, key: str) -> None:
        self.events.append(("press", key))
        if key == "Escape" and self.escape_closes:
            self.visible -= WHOLE_MODAL

    def wait_for_timeout(self, ms: int) -> None:
        self.events.append(("wait_for_timeout", ms))

    def add_locator_handler(self, locator, handler, **kwargs) -> None:
        self.handlers.append((locator.selector, handler, kwargs))


def test_los_selectores_del_modal_filtran_por_visible():
    # La home de Itau tiene cuatro .modal-content y casi todos ocultos: sin `:visible`
    # el locator agarra uno oculto, da is_visible()==False y el modal real pasa
    # desapercibido. Fue exactamente la falla que dejo colgado el scraping.
    assert ":visible" in PROMO_MODAL_SELECTOR
    assert ":visible" in PROMO_MODAL_BACKDROP_SELECTOR
    for selector in PROMO_MODAL_CLOSE_SELECTORS:
        assert ":visible" in selector

    # "No volver a mostrar" tambien es un [data-dismiss=modal] y desactiva el banner
    # en la cuenta para siempre: no puede entrar por un selector generico.
    for selector in PROMO_MODAL_CLOSE_SELECTORS:
        assert "data-dismiss" not in selector


def test_close_promo_modal_clickea_el_span_del_boton(capsys):
    page = _FakeModalPage(visible=WHOLE_MODAL, closes={CLOSE_SPAN: WHOLE_MODAL})

    assert _close_promo_modal(page) is True
    # Gana el span: el onclick de Itau esta ahi, no en el button que lo contiene.
    assert [event for event in page.events if event[0] == "click"] == [
        ("click", CLOSE_SPAN, {"timeout": DEFAULT_MODAL_CLOSE_TIMEOUT_MS})
    ]
    assert "Modal promocional cerrado con" in capsys.readouterr().out


def test_close_promo_modal_no_hace_nada_sin_modal():
    page = _FakeModalPage(visible=set())

    assert _close_promo_modal(page) is False
    # Sin modal no puede haber ni un click ni un Escape ni una espera: el flujo
    # normal no paga nada por este chequeo.
    assert page.events == []


def test_close_promo_modal_sigue_probando_si_el_click_no_cerro_nada():
    # El span se clickea sin error pero no cierra: hay que seguir, no dar por hecho
    # que salio.
    page = _FakeModalPage(visible=WHOLE_MODAL, closes={CLOSE_BUTTON: WHOLE_MODAL})

    assert _close_promo_modal(page) is True
    assert [event[1] for event in page.events if event[0] == "click"] == [
        CLOSE_SPAN,
        CLOSE_BUTTON,
    ]


def test_close_promo_modal_prueba_el_siguiente_selector_si_el_click_falla():
    page = _FakeModalPage(
        visible=WHOLE_MODAL,
        closes={CLOSE_BUTTON: WHOLE_MODAL},
        unclickable={CLOSE_SPAN},
    )

    assert _close_promo_modal(page) is True
    assert [event[1] for event in page.events if event[0] == "click"] == [
        CLOSE_SPAN,
        CLOSE_BUTTON,
    ]


def test_close_promo_modal_detecta_el_backdrop_colgado_sin_modal(capsys):
    # El backdrop es lo que realmente bloquea el click y puede quedar solo.
    page = _FakeModalPage(visible={BACKDROP}, escape_closes=True)

    assert _close_promo_modal(page) is True
    assert ("press", "Escape") in page.events
    assert "Modal promocional cerrado con Escape" in capsys.readouterr().out


def test_close_promo_modal_cae_en_escape_cuando_no_reconoce_el_boton(capsys):
    page = _FakeModalPage(visible={MODAL, BACKDROP}, escape_closes=True)

    assert _close_promo_modal(page) is True
    assert ("press", "Escape") in page.events
    assert "Modal promocional cerrado con Escape" in capsys.readouterr().out


def test_close_promo_modal_avisa_cuando_no_puede_cerrarlo(capsys):
    page = _FakeModalPage(visible={MODAL, BACKDROP}, escape_closes=False)

    assert _close_promo_modal(page) is False
    assert "Detecte el modal promocional pero no pude cerrarlo" in capsys.readouterr().out


def test_register_promo_modal_handler_deja_que_playwright_lo_cierre():
    page = _FakeModalPage(visible=WHOLE_MODAL, closes={CLOSE_SPAN: WHOLE_MODAL})

    assert _register_promo_modal_handler(page) is True

    selector, handler, kwargs = page.handlers[0]
    assert selector == PROMO_MODAL_SELECTOR
    assert kwargs == {"no_wait_after": True}

    # Playwright llama al handler pasandole el locator; tiene que cerrar el modal.
    handler(page.locator(PROMO_MODAL_SELECTOR))
    assert not page.visible & WHOLE_MODAL


def test_register_promo_modal_handler_sigue_sin_soporte_de_playwright(capsys):
    class _SinSoporte(_FakeModalPage):
        def add_locator_handler(self, locator, handler, **kwargs):
            raise NotImplementedError("version vieja de playwright")

    assert _register_promo_modal_handler(_SinSoporte(visible=set())) is False
    assert "No pude registrar el handler del modal promocional" in capsys.readouterr().out


class _FakeBlockedLocator(_FakeModalLocator):
    def wait_for(self, *, state: str, timeout: int) -> None:
        self.page.events.append(("wait_for", self.selector, state, timeout))

    def click(self, **kwargs) -> None:
        if self.selector == "#cajasDeAhorro":
            self.page.target_clicks += 1
            # Reproduce la falla real: el link es visible pero el backdrop se come
            # el click hasta que el modal se cierra.
            if BACKDROP in self.page.visible:
                raise PlaywrightTimeoutError("el backdrop intercepta el click")
        super().click(**kwargs)


class _FakeBlockedPage(_FakeModalPage):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.target_clicks = 0

    def locator(self, selector: str) -> _FakeBlockedLocator:
        return _FakeBlockedLocator(self, selector)


def test_click_when_visible_cierra_el_modal_antes_de_clickear(capsys):
    page = _FakeBlockedPage(visible=WHOLE_MODAL, closes={CLOSE_SPAN: WHOLE_MODAL})

    clicked = _click_when_visible(
        page,
        "#cajasDeAhorro",
        wait_ms=3000,
        success_message="Click OK",
        failure_message="Click fail",
    )

    assert clicked is True
    # Un solo click al objetivo: el modal se cerro antes, no despues de fallar.
    assert page.target_clicks == 1
    output = capsys.readouterr().out
    assert "Modal promocional cerrado" in output
    assert "Click OK" in output
    assert "Click fail" not in output


def test_click_when_visible_reintenta_si_el_modal_aparece_tarde(capsys):
    # El modal sale despues del chequeo, asi que el primer click se lo come el
    # backdrop; recien ahi lo cerramos y reintentamos.
    page = _FakeBlockedPage(visible=set(), closes={CLOSE_SPAN: WHOLE_MODAL})
    original = page.locator

    def _locator(selector: str):
        if selector == PROMO_MODAL_SELECTOR and not page.events:
            page.visible |= WHOLE_MODAL
        return original(selector)

    page.locator = _locator
    page.visible = set(WHOLE_MODAL)

    clicked = _click_when_visible(
        page,
        "#cajasDeAhorro",
        wait_ms=3000,
        success_message="Click OK",
        failure_message="Click fail",
    )

    assert clicked is True
    assert "Click OK" in capsys.readouterr().out


def test_click_when_visible_no_reintenta_si_no_puede_cerrar_el_modal(capsys):
    # El modal esta pero no se puede cerrar: no tiene sentido duplicar la espera.
    page = _FakeBlockedPage(visible={MODAL, BACKDROP}, escape_closes=False)

    clicked = _click_when_visible(
        page,
        "#cajasDeAhorro",
        wait_ms=3000,
        success_message="Click OK",
        failure_message="Click fail",
    )

    assert clicked is False
    assert "Click fail" in capsys.readouterr().out


def test_redact_payload_oculta_clave_y_documento_del_login():
    from gastos_app.scrapper import _redact_payload

    redacted = _redact_payload(
        "segmento=panelPersona&tipo_documento=1&nro_documento=12345678&pass=secreto"
        "&password=secreto&pwd_usuario=&id=login&bfp=eyJmaW5nZXJwcmludCI6"
    )

    assert "12345678" not in redacted
    assert "secreto" not in redacted
    assert "eyJmaW5nZXJwcmludCI6" not in redacted
    assert "segmento=panelPersona" in redacted
    assert "id=login" in redacted


def test_redact_payload_deja_igual_los_payloads_json():
    from gastos_app.scrapper import _redact_payload

    assert _redact_payload('{"pass": 1}') == '{"pass": 1}'


class _FakeSecureLoginPage:
    def __init__(self, url, url_after_wait=None):
        self.url = url
        self._url_after_wait = url_after_wait

    def wait_for_url(self, predicate, wait_until, timeout):
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        if self._url_after_wait is None or not predicate(self._url_after_wait):
            raise PlaywrightTimeoutError("timeout")
        self.url = self._url_after_wait


def test_pass_secure_login_no_hace_nada_si_itau_no_pide_token():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeSecureLoginPage("https://www.itaulink.com.uy/trx/")
    assert _pass_secure_login(page, headless=True, wait_ms=1000) is True


def test_pass_secure_login_espera_el_token_ingresado_a_mano():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeSecureLoginPage(
        "https://www.itaulink.com.uy/trx/inicio-seguro", "https://www.itaulink.com.uy/trx/"
    )
    assert _pass_secure_login(page, headless=False, wait_ms=1000) is True
    assert page.url == "https://www.itaulink.com.uy/trx/"


def test_pass_secure_login_falla_si_nadie_ingresa_el_token():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeSecureLoginPage("https://www.itaulink.com.uy/trx/inicio-seguro")
    assert _pass_secure_login(page, headless=False, wait_ms=1000) is False


def test_pass_secure_login_headless_no_espera():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeSecureLoginPage(
        "https://www.itaulink.com.uy/trx/inicio-seguro", "https://www.itaulink.com.uy/trx/"
    )
    assert _pass_secure_login(page, headless=True, wait_ms=1000) is False


def test_redact_payload_oculta_el_token_del_inicio_seguro():
    from gastos_app.scrapper import _redact_payload

    redacted = _redact_payload("token=740305&tipoToken=ITOKEN&operationID=abc")
    assert "740305" not in redacted
    assert "operationID=abc" in redacted


class _FakeTokenLocator:
    def __init__(self, page, selector):
        self._page = page
        self._selector = selector

    def wait_for(self, state, timeout):
        pass

    def fill(self, value):
        self._page.filled.append(value)

    def press(self, key):
        self._page.pressed_enter = True

    def click(self, timeout=None):
        if self._selector == "button.generar-token":
            self._page.sms_requested = True
        elif self._selector == "#continuar":
            self._page.submit()

    def count(self):
        if self._selector == "#continuar":
            return 1 if self._page.has_continue_button else 0
        return 1

    @property
    def first(self):
        return self


class _FakeTokenPage:
    """Pagina de inicio seguro que acepta solo `valid_token`."""

    def __init__(self, valid_token):
        self.url = "https://www.itaulink.com.uy/trx/inicio-seguro"
        self.valid_token = valid_token
        self.filled: list[str] = []
        self.selected = None
        self.sms_requested = False
        self.pressed_enter = False
        self.has_continue_button = True

    def select_option(self, selector, value, timeout):
        self.selected = value

    def locator(self, selector):
        return _FakeTokenLocator(self, selector)

    def submit(self):
        if self.filled[-1] == self.valid_token:
            self.url = "https://www.itaulink.com.uy/trx/home"

    def wait_for_url(self, predicate, wait_until, timeout):
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        if not predicate(self.url):
            raise PlaywrightTimeoutError("timeout")


def test_pass_secure_login_pide_el_sms_y_usa_el_codigo_de_telegram():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeTokenPage("123456")

    assert _pass_secure_login(page, headless=True, wait_ms=1000, ask_token=lambda attempt: "123456") is True
    assert page.selected == "sms"
    assert page.sms_requested is True
    assert page.url.endswith("/trx/home")


def test_pass_secure_login_elige_itoken_y_usa_el_codigo_de_telegram():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeTokenPage("123456")
    asked = []

    def ask(attempt):
        asked.append(attempt)
        return "999999" if attempt == 1 else "123456"

    assert _pass_secure_login(page, headless=True, wait_ms=1000, ask_token=ask, token_type="itoken") is True
    assert page.selected == "itoken"
    assert page.sms_requested is False
    assert asked == [1, 2]
    assert page.url.endswith("/trx/home")


def test_pass_secure_login_falla_si_no_llega_el_codigo_por_telegram():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeTokenPage("123456")
    assert _pass_secure_login(page, headless=True, wait_ms=1000, ask_token=lambda attempt: None) is False


def test_pass_secure_login_sin_boton_continuar_prueba_con_enter():
    from gastos_app.scrapper import _pass_secure_login

    page = _FakeTokenPage("123456")
    page.has_continue_button = False

    assert _pass_secure_login(page, headless=True, wait_ms=1000, ask_token=lambda attempt: "123456") is False
    assert page.pressed_enter is True
