from __future__ import annotations

import argparse
from pathlib import Path

from gastos_app.pipeline import ImportInputs, inputs_from_statements_dir, run_import


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Importa estados de cuenta y genera JSON de analisis.")
    parser.add_argument("--uyu-xls", type=Path, action="append", default=[], help="Estado de cuenta bancario en pesos")
    parser.add_argument("--usd-xls", type=Path, action="append", default=[], help="Estado de cuenta bancario en dolares")
    parser.add_argument("--card-pdf", type=Path, action="append", default=[], help="Estado de cuenta de tarjeta en PDF")
    parser.add_argument("--statements-dir", type=Path, help="Carpeta con subcarpetas por mes")
    parser.add_argument("--month", action="append", default=[], help="Mes a incluir desde --statements-dir, por ejemplo 2026-03")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    inputs = ImportInputs(
        uyu_xls=args.uyu_xls,
        usd_xls=args.usd_xls,
        card_pdf=args.card_pdf,
    )
    if args.statements_dir:
        folder_inputs = inputs_from_statements_dir(args.statements_dir, args.month or None)
        inputs.uyu_xls.extend(folder_inputs.uyu_xls)
        inputs.usd_xls.extend(folder_inputs.usd_xls)
        inputs.card_pdf.extend(folder_inputs.card_pdf)
    transactions, report = run_import(inputs)
    print(f"Transacciones procesadas: {len(transactions)}")
    print(f"Pendientes de revision: {report['review_count']}")


if __name__ == "__main__":
    main()
