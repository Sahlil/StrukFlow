"""Streamlit Split-Screen Web UI (Fase 2) for Automated Receipt OCR Extractor."""

from __future__ import annotations

import base64
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from core.gemini_extractor import GeminiConfigError, GeminiReceiptExtractor
from core.schemas import (
    CATEGORY_OPTIONS,
    PAYMENT_METHOD_OPTIONS,
    STATUS_AUTO_VERIFIED,
    STATUS_EDITED_BY_USER,
    ExpenseCategory,
    PaymentMethod,
    ReceiptData,
    ReceiptItem,
    validate_receipt_math,
)
from core.sheets_manager import DuplicateReceiptError, SheetsConfigError, SheetsManager
from core.utils import get_mime_type, load_project_env

load_project_env()


def add_log(message: str, level: str = "INFO") -> None:
    """Append a timestamped log entry to Streamlit session state."""
    logs = st.session_state.setdefault("activity_logs", [])
    timestamp = datetime.now().strftime("%H:%M:%S")
    logs.insert(0, f"[{timestamp}] [{level}] {message}")
    if len(logs) > 50:
        del logs[50:]


def receipt_was_edited(original: ReceiptData, current: ReceiptData) -> bool:
    """Return True if the user modified any extracted field compared to AI output."""
    return original.model_dump() != current.model_dump()


def dataframe_to_items(df: pd.DataFrame) -> list[ReceiptItem]:
    """Convert editable Streamlit dataframe rows back into ReceiptItem models."""
    items: list[ReceiptItem] = []
    if df is None or df.empty:
        return items

    for _, row in df.iterrows():
        name = str(row.get("Nama_Barang", "") or "").strip()
        if not name:
            continue
        qty_raw = row.get("Qty", 1)
        unit_raw = row.get("Harga_Satuan", 0)
        total_raw = row.get("Total_Harga_Item", 0)

        qty = float(qty_raw) if pd.notna(qty_raw) else 1.0
        unit_price = int(round(float(unit_raw))) if pd.notna(unit_raw) else 0
        total_price = int(round(float(total_raw))) if pd.notna(total_raw) else int(round(qty * unit_price))

        items.append(
            ReceiptItem(
                item_name=name,
                quantity=qty,
                unit_price=unit_price,
                total_price=total_price,
            )
        )
    return items


def items_to_dataframe(items: list[ReceiptItem]) -> pd.DataFrame:
    """Convert ReceiptItem list into a DataFrame for st.data_editor."""
    rows = [
        {
            "Nama_Barang": item.item_name,
            "Qty": float(item.quantity),
            "Harga_Satuan": int(item.unit_price),
            "Total_Harga_Item": int(item.total_price),
        }
        for item in items
    ]
    if not rows:
        return pd.DataFrame(
            columns=["Nama_Barang", "Qty", "Harga_Satuan", "Total_Harga_Item"]
        )
    return pd.DataFrame(rows)


def render_receipt_preview(file_bytes: bytes, file_name: str, mime_type: str) -> None:
    """Render left-pane preview for uploaded image or PDF receipts."""
    if mime_type == "application/pdf":
        b64_pdf = base64.b64encode(file_bytes).decode("utf-8")
        pdf_html = (
            f'<iframe src="data:application/pdf;base64,{b64_pdf}" '
            'width="100%" height="620" type="application/pdf" '
            'style="border: 1px solid #ddd; border-radius: 6px;"></iframe>'
        )
        st.markdown(pdf_html, unsafe_allow_html=True)
        st.download_button(
            label=f"Unduh PDF ({file_name})",
            data=file_bytes,
            file_name=file_name,
            mime="application/pdf",
            use_container_width=True,
        )
    else:
        st.image(file_bytes, caption=file_name, use_container_width=True)


def get_credential_status() -> dict[str, tuple[bool, str]]:
    """Inspect presence of required environment credentials without leaking secret values."""
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_ok = bool(gemini_key and gemini_key != "your_gemini_api_key_here")

    spreadsheet_id = os.getenv("SPREADSHEET_ID", "").strip()
    sheet_ok = bool(spreadsheet_id and spreadsheet_id != "your_google_spreadsheet_id_here")

    drive_folder_id = os.getenv("DRIVE_FOLDER_ID", "").strip()
    drive_ok = bool(
        drive_folder_id and drive_folder_id != "your_google_drive_folder_id_here"
    )

    sa_path = Path(
        os.getenv("SERVICE_ACCOUNT_FILE")
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        or "service-account-key.json"
    )
    sa_ok = sa_path.is_file()

    return {
        "GEMINI_API_KEY": (gemini_ok, "Tersedia" if gemini_ok else "Belum diatur di .env"),
        "SPREADSHEET_ID": (sheet_ok, "Tersedia" if sheet_ok else "Belum diatur di .env"),
        "DRIVE_FOLDER_ID": (drive_ok, "Tersedia" if drive_ok else "Belum diatur di .env"),
        "Service Account": (sa_ok, str(sa_path) if sa_ok else f"Tidak ditemukan ({sa_path})"),
    }


def render_sidebar() -> None:
    """Render configuration status, sheet setup button, and real-time activity logs."""
    with st.sidebar:
        st.header("Konfigurasi & Status")
        status_map = get_credential_status()
        for label, (ok, detail) in status_map.items():
            icon = "✅" if ok else "⚠️"
            st.markdown(f"**{icon} {label}**: `{detail}`")

        model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        st.caption(f"Model AI: `{model_name}`")

        if st.button("Setup / Verifikasi Tab Sheets", use_container_width=True):
            try:
                sheets = SheetsManager()
                created_map = sheets.ensure_worksheets(create_dashboard=True)
                summary = ", ".join(
                    f"{name} ({'baru' if created else 'ada'})"
                    for name, created in created_map.items()
                )
                add_log(f"Verifikasi tab Sheets berhasil: {summary}", "SUCCESS")
                st.success(f"Tab Google Sheets siap: {summary}")
            except Exception as exc:
                add_log(f"Gagal setup Google Sheets: {exc}", "ERROR")
                st.error(f"Gagal menghubungkan ke Google Sheets: {exc}")

        st.divider()
        st.subheader("Log Aktivitas Real-Time")
        logs: list[str] = st.session_state.get("activity_logs", [])
        if logs:
            st.code("\n".join(logs), language="text")
        else:
            st.caption("Belum ada aktivitas pada sesi ini.")


def _check_duplicate_safe(transaction_id: str) -> tuple[bool | None, str | None]:
    """Check if transaction_id exists in Google Sheets; return (is_dup, error_message)."""
    try:
        sheets = SheetsManager()
        return sheets.is_duplicate(transaction_id), None
    except (SheetsConfigError, ImportError) as exc:
        return None, str(exc)
    except Exception as exc:
        return None, str(exc)


def render_extraction_workspace() -> None:
    """Render the main split-screen upload, extraction, validation, and save UI."""
    uploaded_file = st.file_uploader(
        "Unggah Foto Struk atau Dokumen Invoice (JPG, PNG, WEBP, PDF)",
        type=["jpg", "jpeg", "png", "webp", "pdf"],
    )

    if uploaded_file is not None:
        file_bytes = uploaded_file.getvalue()
        file_signature = f"{uploaded_file.name}:{len(file_bytes)}"

        if st.session_state.get("active_file_signature") != file_signature:
            st.session_state["active_file_signature"] = file_signature
            st.session_state.pop("original_receipt", None)
            st.session_state.pop("duplicate_check_cache", None)
            add_log(f"File diunggah: {uploaded_file.name} ({len(file_bytes):,} bytes)")

        action_col1, action_col2 = st.columns([1, 3])
        with action_col1:
            extract_clicked = st.button(
                "Ekstrak Data dengan Gemini",
                type="primary",
                use_container_width=True,
            )
        with action_col2:
            st.caption(
                "Gemini 2.5 Flash membaca gambar/PDF langsung dan menghasilkan JSON terstruktur sesuai skema."
            )

        if extract_clicked:
            with st.spinner("Membaca struk dengan Gemini API..."):
                try:
                    mime_type = get_mime_type(uploaded_file.name)
                    extractor = GeminiReceiptExtractor()
                    extracted = extractor.extract_from_bytes(file_bytes, mime_type)
                    st.session_state["original_receipt"] = extracted
                    st.session_state["receipt_nonce"] = st.session_state.get("receipt_nonce", 0) + 1
                    st.session_state.pop("duplicate_check_cache", None)
                    add_log(
                        f"Ekstraksi sukses: {extracted.merchant_name} "
                        f"({extracted.transaction_date}, Rp {extracted.grand_total:,})",
                        "SUCCESS",
                    )
                except GeminiConfigError as exc:
                    add_log(f"Konfigurasi Gemini belum lengkap: {exc}", "ERROR")
                    st.error(str(exc))
                except Exception as exc:
                    add_log(f"Ekstraksi gagal: {exc}", "ERROR")
                    st.error(f"Gagal mengekstrak struk: {exc}")

        mime_type = get_mime_type(uploaded_file.name)
        col_left, col_right = st.columns([1, 1.25], gap="large")

        with col_left:
            st.subheader("Pratinjau Dokumen Asli")
            render_receipt_preview(file_bytes, uploaded_file.name, mime_type)
            original_receipt: ReceiptData | None = st.session_state.get("original_receipt")
            if original_receipt and original_receipt.confidence_notes:
                st.info(f"**Catatan AI:** {original_receipt.confidence_notes}")

        with col_right:
            st.subheader("Validasi & Koreksi Manual")
            original_receipt = st.session_state.get("original_receipt")
            if original_receipt is None:
                st.info("Klik tombol **Ekstrak Data dengan Gemini** untuk memproses struk ini.")
                return

            nonce = st.session_state.get("receipt_nonce", 0)

            meta_col1, meta_col2 = st.columns(2)
            with meta_col1:
                merchant_name = st.text_input(
                    "Nama Merchant",
                    value=original_receipt.merchant_name,
                    key=f"merchant_{nonce}",
                )
                transaction_date = st.text_input(
                    "Tanggal Struk (YYYY-MM-DD)",
                    value=original_receipt.transaction_date,
                    key=f"date_{nonce}",
                )
                receipt_number = st.text_input(
                    "No. Referensi / Invoice",
                    value=original_receipt.receipt_number,
                    key=f"ref_{nonce}",
                )

            with meta_col2:
                cat_index = (
                    CATEGORY_OPTIONS.index(original_receipt.category.value)
                    if original_receipt.category.value in CATEGORY_OPTIONS
                    else len(CATEGORY_OPTIONS) - 1
                )
                category_str = st.selectbox(
                    "Kategori Pengeluaran",
                    options=CATEGORY_OPTIONS,
                    index=cat_index,
                    key=f"cat_{nonce}",
                )
                pay_index = (
                    PAYMENT_METHOD_OPTIONS.index(original_receipt.payment_method.value)
                    if original_receipt.payment_method.value in PAYMENT_METHOD_OPTIONS
                    else len(PAYMENT_METHOD_OPTIONS) - 1
                )
                payment_str = st.selectbox(
                    "Metode Pembayaran",
                    options=PAYMENT_METHOD_OPTIONS,
                    index=pay_index,
                    key=f"pay_{nonce}",
                )

            st.markdown("**Rincian Barang (`Detail_Item`)**")
            items_df = st.data_editor(
                items_to_dataframe(original_receipt.items),
                num_rows="dynamic",
                use_container_width=True,
                key=f"items_editor_{nonce}",
                column_config={
                    "Nama_Barang": st.column_config.TextColumn("Nama Barang", required=True),
                    "Qty": st.column_config.NumberColumn("Qty", min_value=0.0, step=1.0),
                    "Harga_Satuan": st.column_config.NumberColumn("Harga Satuan (Rp)", min_value=0, step=500),
                    "Total_Harga_Item": st.column_config.NumberColumn("Total Harga Item (Rp)", min_value=0, step=500),
                },
            )

            num_col1, num_col2, num_col3, num_col4 = st.columns(4)
            with num_col1:
                subtotal = int(
                    st.number_input(
                        "Subtotal (Rp)",
                        min_value=0,
                        value=int(original_receipt.subtotal),
                        step=500,
                        key=f"subtotal_{nonce}",
                    )
                )
            with num_col2:
                tax_amount = int(
                    st.number_input(
                        "Pajak / PPN (Rp)",
                        min_value=0,
                        value=int(original_receipt.tax_amount),
                        step=100,
                        key=f"tax_{nonce}",
                    )
                )
            with num_col3:
                discount_amount = int(
                    st.number_input(
                        "Diskon (Rp)",
                        min_value=0,
                        value=int(original_receipt.discount_amount),
                        step=500,
                        key=f"discount_{nonce}",
                    )
                )
            with num_col4:
                grand_total = int(
                    st.number_input(
                        "Total Bayar (Rp)",
                        min_value=0,
                        value=int(original_receipt.grand_total),
                        step=500,
                        key=f"total_{nonce}",
                    )
                )

            try:
                edited_receipt = ReceiptData(
                    merchant_name=merchant_name,
                    transaction_date=transaction_date,
                    receipt_number=receipt_number,
                    category=ExpenseCategory(category_str),
                    items=dataframe_to_items(items_df),
                    subtotal=subtotal,
                    tax_amount=tax_amount,
                    discount_amount=discount_amount,
                    grand_total=grand_total,
                    payment_method=PaymentMethod(payment_str),
                    confidence_notes=original_receipt.confidence_notes,
                )
            except Exception as exc:
                st.error(f"Input belum valid: {exc}")
                return

            st.caption(f"ID Transaksi (MD5): `{edited_receipt.transaction_id}`")

            # Mathematical validation banner
            math_result = validate_receipt_math(edited_receipt)
            if math_result.is_valid:
                st.success(
                    f"Validasi matematis lolos: Subtotal ({edited_receipt.subtotal:,}) + "
                    f"Pajak ({edited_receipt.tax_amount:,}) - Diskon ({edited_receipt.discount_amount:,}) "
                    f"= Total Bayar ({edited_receipt.grand_total:,})."
                )
            else:
                warning_lines = "\n".join(f"- {w}" for w in math_result.warnings)
                st.warning(
                    "**Peringatan Validasi Matematis — periksa kembali angka sebelum menyimpan:**\n"
                    f"{warning_lines}"
                )

            # Duplicate check against Google Sheets
            tx_id = edited_receipt.transaction_id
            dup_cache: dict[str, tuple[bool | None, str | None]] = st.session_state.setdefault(
                "duplicate_check_cache", {}
            )
            if tx_id not in dup_cache:
                dup_cache[tx_id] = _check_duplicate_safe(tx_id)
            is_dup, dup_err = dup_cache[tx_id]

            allow_duplicate = False
            if is_dup is True:
                st.warning(
                    f"⚠️ **Struk ini terindikasi sudah pernah diinput sebelumnya** "
                    f"(`ID_Transaksi: {tx_id}`)."
                )
                allow_duplicate = st.checkbox(
                    "Saya yakin ingin tetap menyimpan data duplikat ini",
                    value=False,
                    key=f"allow_dup_{nonce}",
                )
            elif dup_err:
                st.caption(f"Pengecekan duplikat otomatis dilewati: {dup_err}")

            edited_flag = receipt_was_edited(original_receipt, edited_receipt)
            status_validasi = STATUS_EDITED_BY_USER if edited_flag else STATUS_AUTO_VERIFIED
            st.caption(f"Status Validasi yang akan dicatat: **{status_validasi}**")

            save_disabled = bool(is_dup is True and not allow_duplicate)
            if st.button(
                "Simpan ke Google Sheets",
                type="primary",
                use_container_width=True,
                disabled=save_disabled,
                key=f"save_btn_{nonce}",
            ):
                with st.spinner("Mengirim data ke Google Sheets..."):
                    try:
                        sheets = SheetsManager()
                        sheets.ensure_worksheets(create_dashboard=True)
                        result = sheets.save_receipt(
                            edited_receipt,
                            status_validasi=status_validasi,
                            allow_duplicate=allow_duplicate,
                        )
                        dup_cache[tx_id] = (True, None)
                        add_log(
                            f"Tersimpan ke Sheets: {edited_receipt.merchant_name} "
                            f"(ID={result.transaction_id}, {result.items_written} item, {result.status_validasi})",
                            "SUCCESS",
                        )
                        st.success(
                            f"Berhasil disimpan ke Google Sheets! "
                            f"ID: `{result.transaction_id}` | Item: `{result.items_written}` | "
                            f"Status: `{result.status_validasi}`"
                        )
                    except DuplicateReceiptError as exc:
                        add_log(str(exc), "WARNING")
                        st.warning(str(exc))
                    except Exception as exc:
                        add_log(f"Gagal menyimpan ke Google Sheets: {exc}", "ERROR")
                        st.error(f"Gagal menyimpan ke Google Sheets: {exc}")


def render_history_tab() -> None:
    """Render recent transactions fetched from Google Sheets Rekap_Transaksi."""
    st.subheader("Riwayat Transaksi Terakhir (`Rekap_Transaksi`)")
    if st.button("Muat Ulang Data dari Google Sheets"):
        st.session_state.pop("recent_transactions_cache", None)

    if "recent_transactions_cache" not in st.session_state:
        try:
            sheets = SheetsManager()
            st.session_state["recent_transactions_cache"] = (
                sheets.get_recent_transactions(limit=50),
                None,
            )
        except Exception as exc:
            st.session_state["recent_transactions_cache"] = ([], str(exc))

    records, err = st.session_state["recent_transactions_cache"]
    if err:
        st.info(f"Belum dapat memuat riwayat dari Google Sheets: {err}")
        return

    if not records:
        st.info("Belum ada transaksi yang tercatat di tab Rekap_Transaksi.")
        return

    df = pd.DataFrame(records)
    m1, m2, m3 = st.columns(3)
    m1.metric("Jumlah Transaksi (ditampilkan)", len(df))
    if "Total_Bayar" in df.columns:
        numeric_totals = pd.to_numeric(df["Total_Bayar"], errors="coerce").fillna(0)
        m2.metric("Total Nominal", f"Rp {int(numeric_totals.sum()):,}")
    if "Kategori" in df.columns:
        m3.metric("Kategori Unik", int(df["Kategori"].nunique()))

    st.dataframe(df, use_container_width=True)


def main() -> None:
    st.set_page_config(
        page_title="Automated Receipt OCR Extractor",
        page_icon="🧾",
        layout="wide",
    )
    st.title("🧾 Automated Invoice & Receipt OCR Extractor")
    st.caption(
        "Ekstraksi struk & invoice otomatis menggunakan Gemini 2.5 Flash "
        "dengan validasi split-screen dan sinkronisasi ke Google Sheets."
    )

    render_sidebar()

    tab_extract, tab_history = st.tabs(["Ekstraksi & Validasi Struk", "Riwayat Transaksi"])
    with tab_extract:
        render_extraction_workspace()
    with tab_history:
        render_history_tab()


if __name__ == "__main__":
    main()
