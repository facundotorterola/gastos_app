from gastos_app.analysis import build_report
from gastos_app.models import NormalizedTransaction


def test_build_report_excludes_transfers_from_expenses():
    transactions = [
        NormalizedTransaction(
            date="2026-03-01",
            description="Sueldo",
            amount=10000,
            currency="UYU",
            type="income",
            category="ingreso",
            source="bank_account_uyu",
            raw_description="Sueldo",
            source_file="source.xls",
            account_id="uyu",
            document_type="bank_statement",
            reference=None,
            confidence=1.0,
            needs_review=False,
        ),
        NormalizedTransaction(
            date="2026-03-02",
            description="Traspaso a ahorro",
            amount=-3000,
            currency="UYU",
            type="expense",
            category="transfer",
            source="bank_account_uyu",
            raw_description="Traspaso a ahorro",
            source_file="source.xls",
            account_id="uyu",
            document_type="bank_statement",
            reference=None,
            confidence=1.0,
            needs_review=False,
        ),
        NormalizedTransaction(
            date="2026-03-03",
            description="Supermercado",
            amount=-2500,
            currency="UYU",
            type="expense",
            category="supermercado",
            source="bank_account_uyu",
            raw_description="Supermercado",
            source_file="source.xls",
            account_id="uyu",
            document_type="bank_statement",
            reference=None,
            confidence=1.0,
            needs_review=False,
        ),
    ]

    report = build_report(transactions)
    assert report["monthly_summary"]["2026-03"]["UYU"]["income"] == 10000
    assert report["monthly_summary"]["2026-03"]["UYU"]["expense"] == 2500
    assert report["monthly_summary"]["2026-03"]["UYU"]["balance"] == 7500
