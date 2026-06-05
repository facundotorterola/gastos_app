from pathlib import Path

from gastos_app.models import NormalizedTransaction
from gastos_app.pipeline import deduplicate_transactions, parse_paths


def test_deduplicate_transactions_keeps_unique_ids():
    base = dict(
        date="2026-03-25",
        description="COMPRA TEST",
        amount=-100.0,
        currency="UYU",
        type="expense",
        category="otros",
        source="bank_account_uyu",
        raw_description="COMPRA TEST",
        source_file="a.xls",
        account_id="123",
        document_type="bank_statement",
        reference="REF1",
        confidence=0.2,
        needs_review=True,
    )
    first = NormalizedTransaction(**base)
    second = NormalizedTransaction(**base)
    third = NormalizedTransaction(**{**base, "reference": "REF2"})

    deduped = deduplicate_transactions([first, second, third])
    assert len(deduped) == 2


def test_parse_paths_supports_multiple_entries():
    paths = parse_paths([Path("/tmp/a.xls"), "/tmp/b.xls"])
    assert paths == [Path("/tmp/a.xls"), Path("/tmp/b.xls")]
