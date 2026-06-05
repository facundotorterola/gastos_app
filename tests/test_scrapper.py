from __future__ import annotations

import sys
from pathlib import Path

from gastos_app.scrapper import _click_when_visible, main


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
