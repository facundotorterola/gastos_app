from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from gastos_app.models import RawStatement


class StatementParser(ABC):
    source: str
    document_type: str
    default_currency: str

    @abstractmethod
    def parse(self, file_path: Path) -> RawStatement:
        raise NotImplementedError
