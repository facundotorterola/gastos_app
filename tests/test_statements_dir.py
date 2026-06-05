from pathlib import Path

from gastos_app.pipeline import discover_statement_months, inputs_from_statements_dir


def test_discover_statement_months_reads_month_folders(tmp_path: Path):
    month_dir = tmp_path / "2026-03"
    month_dir.mkdir()
    (month_dir / "cuenta_uyu.xls").write_text("x", encoding="utf-8")
    (month_dir / "cuenta_usd.xls").write_text("x", encoding="utf-8")
    (month_dir / "tarjeta.pdf").write_text("x", encoding="utf-8")

    discovered = discover_statement_months(tmp_path)

    assert "2026-03" in discovered
    assert len(discovered["2026-03"]["uyu_xls"]) == 1
    assert len(discovered["2026-03"]["usd_xls"]) == 1
    assert len(discovered["2026-03"]["card_pdf"]) == 1


def test_inputs_from_statements_dir_filters_selected_months(tmp_path: Path):
    for month in ("2026-01", "2026-02"):
        month_dir = tmp_path / month
        month_dir.mkdir()
        (month_dir / "cuenta_uyu.xls").write_text("x", encoding="utf-8")

    inputs = inputs_from_statements_dir(tmp_path, ["2026-02"])

    assert len(inputs.uyu_xls) == 1
    assert inputs.uyu_xls[0].parent.name == "2026-02"
