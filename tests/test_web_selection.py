from gastos_app.analysis import build_report
from gastos_app.models import NormalizedTransaction


def test_marking_transaction_for_review_updates_report():
    transaction = NormalizedTransaction(
        date="2026-03-16",
        description="DEB. CAMBIOSTOLD29491753",
        amount=-3116.0,
        currency="UYU",
        type="expense",
        category="servicios_profesionales",
        source="bank_account_uyu",
        raw_description="DEB. CAMBIOSTOLD29491753",
        source_file="source.xls",
        account_id="uyu",
        document_type="bank_statement",
        reference=None,
        confidence=0.99,
        needs_review=False,
    )

    transaction.needs_review = True
    transaction.confidence = 0.2
    report = build_report([transaction])
    assert report["review_count"] == 1
