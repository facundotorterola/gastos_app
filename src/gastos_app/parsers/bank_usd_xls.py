from __future__ import annotations

import re
from pathlib import Path

from gastos_app.models import RawStatement
from gastos_app.parsers.bank_uyu_xls import BankUyuXlsParser


class BankUsdXlsParser(BankUyuXlsParser):
    source = "bank_account_usd"
    default_currency = "USD"

    def parse(self, file_path: Path) -> RawStatement:
        statement = super().parse(file_path)
        statement.source = self.source
        statement.currency = self.default_currency
        statement.account_id = self._extract_account_id(file_path, statement.account_id)
        for entry in statement.entries:
            entry.currency = self.default_currency
        return statement

    @staticmethod
    def _extract_account_id(file_path: Path, current_account_id: str) -> str:
        if current_account_id.isdigit():
            return current_account_id
        match = re.search(r"(\d{7})", file_path.stem)
        if match:
            return match.group(1)
        return current_account_id
