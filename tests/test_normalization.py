from gastos_app.models import RawEntry, RawStatement
from gastos_app.normalization import normalize_statement


def test_normalization_marks_transfer():
    statement = RawStatement(
        source="bank_account_uyu",
        account_id="123",
        currency="UYU",
        document_type="bank_statement",
        source_file="source.xls",
        entries=[
            RawEntry(
                posting_date="2026-03-05",
                description="TRASPASO A 2993577ILINK",
                amount=-500,
                currency="UYU",
                movement_type="expense",
            )
        ],
    )

    normalized = normalize_statement(statement)
    assert normalized[0].category == "transfer"
    assert normalized[0].transfer_group == "internal_transfer"
