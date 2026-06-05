from pathlib import Path

from gastos_app.parsers.bank_usd_xls import BankUsdXlsParser


def test_extract_account_id_from_filename_when_needed():
    parser = BankUsdXlsParser()
    account_id = parser._extract_account_id(Path("Estado_De_Cuenta_3753950.xls"), "bank_uyu")
    assert account_id == "3753950"
