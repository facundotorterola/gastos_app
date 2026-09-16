from __future__ import annotations

from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from gastos_app.analysis import build_report
from gastos_app.classification import (
    canonicalize_description,
    is_never_learned,
    learn_category,
    learn_transaction_category,
)
from gastos_app.config import ANALYSIS_DIR, KNOWN_CATEGORIES, NORMALIZED_DIR, STATEMENTS_DIR
from gastos_app.models import NormalizedTransaction
from gastos_app.pipeline import ImportInputs, discover_statement_months, inputs_from_statements_dir, run_import
from gastos_app.storage import load_transactions, read_json, save_transactions, write_json


def _default_file(label: str) -> str:
    candidates = {
        "uyu": Path("/Users/facundotorterola/Downloads/Estado_De_Cuenta_3753969.xls"),
        "usd": Path("/Users/facundotorterola/Downloads/Estado_De_Cuenta_3753950.xls"),
        "card": Path("/Users/facundotorterola/Downloads/V_22.pdf"),
    }
    candidate = candidates.get(label)
    return str(candidate) if candidate and candidate.exists() else ""


def _parse_path_list(raw_value: str) -> list[Path]:
    return [Path(line.strip()) for line in raw_value.splitlines() if line.strip()]


def _load_state() -> tuple[list[NormalizedTransaction], dict]:
    tx_path = NORMALIZED_DIR / "transactions.json"
    report_path = ANALYSIS_DIR / "report.json"
    transactions = load_transactions(tx_path) if tx_path.exists() else []
    report = read_json(report_path, default={}) if report_path.exists() else {}
    return transactions, report


def _tx_dataframe(transactions: list[NormalizedTransaction]) -> pd.DataFrame:
    if not transactions:
        return pd.DataFrame()
    frame = pd.DataFrame([transaction.to_dict() for transaction in transactions])
    frame["abs_amount"] = frame["amount"].abs()
    frame["month"] = frame["date"].str.slice(0, 7)
    return frame


def _filter_transactions(
    frame: pd.DataFrame,
    selected_months: list[str],
    selected_currencies: list[str],
    selected_sources: list[str],
    selected_categories: list[str],
) -> pd.DataFrame:
    return frame[
        frame["month"].isin(selected_months)
        & frame["currency"].isin(selected_currencies)
        & frame["source"].isin(selected_sources)
        & frame["category"].isin(selected_categories)
    ]


def _build_currency_summary(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=["currency", "income", "expenses", "balance", "review_count"])

    income_by_currency = frame.loc[frame["type"] == "income"].groupby("currency")["amount"].sum()
    expenses_by_currency = (
        frame.loc[(frame["type"] == "expense") & (~frame["category"].isin(["transfer", "card_payment"]))]
        .groupby("currency")["abs_amount"]
        .sum()
    )
    reviews_by_currency = frame.groupby("currency")["needs_review"].sum()
    currencies = sorted(frame["currency"].unique())
    summary = pd.DataFrame({"currency": currencies})
    summary["income"] = summary["currency"].map(income_by_currency).fillna(0.0)
    summary["expenses"] = summary["currency"].map(expenses_by_currency).fillna(0.0)
    summary["review_count"] = summary["currency"].map(reviews_by_currency).fillna(0).astype(int)
    summary["balance"] = summary["income"] - summary["expenses"]
    return summary[["currency", "income", "expenses", "balance", "review_count"]]


def _persist_transactions(transactions: list[NormalizedTransaction]) -> None:
    report = build_report(transactions)
    save_transactions(transactions, NORMALIZED_DIR / "transactions.json")
    write_json(ANALYSIS_DIR / "report.json", report)


def _render_summary(transactions: list[NormalizedTransaction], frame: pd.DataFrame) -> None:
    if frame.empty:
        st.info("Todavia no hay transacciones procesadas.")
        return

    month_options = sorted(frame["month"].unique())
    currency_options = sorted(frame["currency"].unique())
    source_options = sorted(frame["source"].unique())
    category_options = sorted(frame["category"].unique())
    default_months = [month_options[-1]] if month_options else []

    st.subheader("Filtros")
    filter_col1, filter_col2, filter_col3, filter_col4 = st.columns(4)
    selected_months = filter_col1.multiselect("Mes", options=month_options, default=default_months)
    selected_currencies = filter_col2.multiselect("Moneda", options=currency_options, default=currency_options)
    selected_sources = filter_col3.multiselect("Origen", options=source_options, default=source_options)
    quick_category = filter_col4.selectbox("Categoria rapida", options=["Todas", *category_options], index=0)

    default_categories = category_options if quick_category == "Todas" else [quick_category]
    selected_categories = st.multiselect("Categorias", options=category_options, default=default_categories)

    filtered = _filter_transactions(
        frame,
        selected_months=selected_months,
        selected_currencies=selected_currencies,
        selected_sources=selected_sources,
        selected_categories=selected_categories,
    )

    st.subheader("Resumen por moneda")
    summary_frame = _build_currency_summary(filtered).sort_values("currency")
    if summary_frame.empty:
        st.info("No hay datos para los filtros seleccionados.")
        return
    summary_columns = st.columns(max(len(summary_frame), 1))
    for column, row in zip(summary_columns, summary_frame.to_dict("records")):
        currency = row["currency"]
        column.markdown(f"**{currency}**")
        column.metric("Ingresos", f"{row['income']:,.2f} {currency}")
        column.metric("Gastos", f"{row['expenses']:,.2f} {currency}")
        column.metric("Balance", f"{row['balance']:,.2f} {currency}")
        column.metric("Pendientes", str(int(row["review_count"])))

    category_frame = (
        filtered[
            (filtered["type"] == "expense") & (~filtered["category"].isin(["transfer", "card_payment"]))
        ]
        .groupby(["currency", "category"], as_index=False)["abs_amount"]
        .sum()
        .rename(columns={"abs_amount": "total"})
    )
    st.subheader("Gastos por categoria")
    st.dataframe(category_frame, use_container_width=True)
    if not category_frame.empty:
        currencies = category_frame["currency"].drop_duplicates().tolist()
        chart_columns = st.columns(max(len(currencies), 1))
        for column, currency in zip(chart_columns, currencies):
            currency_frame = category_frame[category_frame["currency"] == currency]
            chart = (
                alt.Chart(currency_frame)
                .mark_bar()
                .encode(
                    x=alt.X("category:N", sort="-y", title="Categoria"),
                    y=alt.Y("total:Q", title=f"Monto ({currency})"),
                    tooltip=["category", "total"],
                )
            )
            column.markdown(f"**{currency}**")
            column.altair_chart(chart, use_container_width=True)

    st.subheader("Timeline")
    timeline = filtered.groupby(["date", "currency"], as_index=False)["amount"].sum()
    if not timeline.empty:
        line = (
            alt.Chart(timeline)
            .mark_line(point=True)
            .encode(x="date:T", y="amount:Q", color="currency:N", tooltip=["date", "currency", "amount"])
        )
        st.altair_chart(line, use_container_width=True)

    st.subheader("Transacciones")
    display_columns = [
        "date",
        "description",
        "amount",
        "currency",
        "type",
        "category",
        "source",
        "confidence",
        "needs_review",
    ]
    display_frame = filtered[["id", *display_columns]].sort_values(["date", "amount"], ascending=[False, True])
    selection = st.dataframe(
        display_frame[display_columns],
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
    )

    selected_rows = selection.get("selection", {}).get("rows", []) if selection else []
    if selected_rows:
        selected_index = selected_rows[0]
        selected_id = display_frame.iloc[selected_index]["id"]
        selected_transaction = next((transaction for transaction in transactions if transaction.id == selected_id), None)
        if selected_transaction is not None:
            st.caption(
                f"Seleccionado: {selected_transaction.date} | {selected_transaction.description} | "
                f"{selected_transaction.amount:.2f} {selected_transaction.currency}"
            )
            if selected_transaction.needs_review:
                st.info("Este gasto ya esta marcado para revision.")
            elif st.button("Marcar seleccionado para revision"):
                selected_transaction.needs_review = True
                selected_transaction.confidence = min(selected_transaction.confidence, 0.2)
                _persist_transactions(transactions)
                st.success("Movimiento marcado para revision.")
                st.rerun()


def _render_review(transactions: list[NormalizedTransaction]) -> list[NormalizedTransaction]:
    pending = [transaction for transaction in transactions if transaction.needs_review]
    if not pending:
        st.success("No hay transacciones pendientes de revision.")
        return transactions

    st.subheader("Correcciones manuales")
    pending_months = sorted({transaction.date[:7] for transaction in pending}, reverse=True)
    pending_counts = {
        month: sum(1 for transaction in pending if transaction.date.startswith(month))
        for month in pending_months
    }
    month_labels = [f"{month} ({pending_counts[month]})" for month in pending_months]
    selected_month_label = st.selectbox("Mes con pendientes", options=month_labels, index=0)
    selected_month = selected_month_label.split(" ", 1)[0]
    visible_pending = [transaction for transaction in pending if transaction.date.startswith(selected_month)]
    st.caption(f"Mostrando {len(visible_pending)} movimientos pendientes de {selected_month}.")

    updates: dict[str, str] = {}
    for transaction in visible_pending:
        updates[transaction.id] = st.selectbox(
            f"{transaction.date} | {transaction.description} | {transaction.amount:.2f} {transaction.currency}",
            options=KNOWN_CATEGORIES,
            index=KNOWN_CATEGORIES.index(transaction.category) if transaction.category in KNOWN_CATEGORIES else KNOWN_CATEGORIES.index("otros"),
            key=f"review-{transaction.id}",
        )

    if st.button("Guardar correcciones del mes"):
        learned_updates: dict[str, str] = {}
        updated_transactions: list[NormalizedTransaction] = []
        for transaction in transactions:
            new_category = updates.get(transaction.id)
            if not new_category or new_category == transaction.category:
                continue
            if is_never_learned(transaction.description):
                # Marketplace: la correccion vale para esta compra y no se
                # propaga al resto, que puede ser cualquier otra cosa.
                learn_transaction_category(transaction.id, new_category)
                transaction.category = new_category
                transaction.needs_review = False
                transaction.confidence = 0.99
                continue
            learn_category(transaction.description, new_category)
            learned_updates[canonicalize_description(transaction.description)] = new_category

        for transaction in transactions:
            normalized_description = canonicalize_description(transaction.description)
            learned_category = learned_updates.get(normalized_description)
            if learned_category:
                transaction.category = learned_category
                transaction.needs_review = False
                transaction.confidence = 0.99
            updated_transactions.append(transaction)

        _persist_transactions(updated_transactions)
        st.success("Correcciones guardadas.")
        st.rerun()
    return transactions


def run_app() -> None:
    st.set_page_config(page_title="Gastos Personales", layout="wide")
    st.title("Control de Gastos Personales")

    with st.sidebar:
        st.header("Procesar carpeta mensual")
        statements_dir = st.text_input("Carpeta de estados", value=str(STATEMENTS_DIR))
        discovered_months = discover_statement_months(Path(statements_dir)) if statements_dir else {}
        if discovered_months:
            month_options = list(discovered_months.keys())
            selected_folder_months = st.multiselect("Meses detectados", options=month_options, default=month_options)
            summary_lines = []
            for month in selected_folder_months:
                month_files = discovered_months[month]
                summary_lines.append(
                    f"{month}: UYU {len(month_files['uyu_xls'])} | USD {len(month_files['usd_xls'])} | Tarjeta {len(month_files['card_pdf'])}"
                )
            if summary_lines:
                st.caption("\n".join(summary_lines))
            if st.button("Procesar carpeta de estados"):
                inputs = inputs_from_statements_dir(Path(statements_dir), selected_folder_months)
                if not (inputs.uyu_xls or inputs.usd_xls or inputs.card_pdf):
                    st.warning("No se encontraron archivos validos en los meses seleccionados.")
                else:
                    run_import(inputs)
                    st.success("Carpeta procesada.")
                    st.rerun()
        else:
            st.caption("No se detectaron subcarpetas mensuales en esa ruta todavia.")

        st.header("Importar archivos")
        uyu_path = st.text_area("Cuenta UYU (.xls)", value=_default_file("uyu"), help="Una ruta por linea")
        usd_path = st.text_area("Cuenta USD (.xls)", value=_default_file("usd"), help="Una ruta por linea")
        card_path = st.text_area("Tarjeta (.pdf)", value=_default_file("card"), help="Una ruta por linea")
        if st.button("Procesar archivos"):
            inputs = ImportInputs(
                uyu_xls=_parse_path_list(uyu_path),
                usd_xls=_parse_path_list(usd_path),
                card_pdf=_parse_path_list(card_path),
            )
            run_import(inputs)
            st.success("Archivos procesados.")
            st.rerun()

    transactions, _report = _load_state()
    frame = _tx_dataframe(transactions)
    _render_summary(transactions, frame)
    _render_review(transactions)
