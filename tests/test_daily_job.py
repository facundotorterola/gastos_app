from __future__ import annotations

import sys

from gastos_app.daily_job import main
from gastos_app.scrapper import DEFAULT_OUTPUT_DIR


class _FakeDeliveryResult:
    def __init__(self, channel: str):
        self.channel = channel
        self.status_code = 200
        self.response_body = "ok"


def test_daily_job_runs_scrape_and_delivery(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "ITAU_DOCUMENTO=12345678",
                "ITAU_PASSWORD=secreto",
            ]
        ),
        encoding="utf-8",
    )
    saved_path = tmp_path / "data-2026-06-04.json"
    captured: dict[str, object] = {}

    def fake_run_scrape(**kwargs):
        captured["scrape_kwargs"] = kwargs
        return saved_path

    monkeypatch.setattr("gastos_app.daily_job.run_scrape", fake_run_scrape)
    monkeypatch.setattr(
        "gastos_app.daily_job.load_notification_transactions",
        lambda source, requested_date=None: ([], source, "Itaú"),
    )
    monkeypatch.setattr(
        "gastos_app.daily_job.build_notification_messages",
        lambda *args, **kwargs: [("daily", "Resumen actualizado")],
    )
    monkeypatch.setattr(
        "gastos_app.daily_job.deliver_notification_messages",
        lambda messages, channels, timeout_seconds: (
            [_FakeDeliveryResult(channel) for channel in channels],
            [],
        ),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "daily-job",
            "--env-file",
            str(env_file),
            "--channel",
            "telegram",
        ],
    )

    main()
    output = capsys.readouterr().out

    assert captured["scrape_kwargs"] == {
        "documento": "12345678",
        "password": "secreto",
        "url": "https://www.itau.com.uy/inst/",
        "account_href": None,
        "output_dir": DEFAULT_OUTPUT_DIR,
        "headless": True,
        "wait_ms": 60000,
    }
    assert "telegram: enviado (200)" in output


def test_daily_job_dry_run_validates_channel_config(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "ITAU_DOCUMENTO=12345678",
                "ITAU_PASSWORD=secreto",
                "CALLMEBOT_PHONE=+59812345678",
                "CALLMEBOT_APIKEY=apikey",
            ]
        ),
        encoding="utf-8",
    )
    saved_path = tmp_path / "data-2026-06-04.json"

    monkeypatch.setattr("gastos_app.daily_job.run_scrape", lambda **kwargs: saved_path)
    monkeypatch.setattr(
        "gastos_app.daily_job.load_notification_transactions",
        lambda source, requested_date=None: ([], source, "Itaú"),
    )
    monkeypatch.setattr(
        "gastos_app.daily_job.build_notification_messages",
        lambda *args, **kwargs: [("daily", "Resumen actualizado")],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "daily-job",
            "--env-file",
            str(env_file),
            "--channel",
            "whatsapp",
            "--dry-run",
        ],
    )

    main()
    output = capsys.readouterr().out

    assert "Resumen actualizado" in output
    assert "Dry run OK para: whatsapp" in output
