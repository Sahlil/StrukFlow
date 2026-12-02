"""Google Sheets manager with Service Account auth, duplicate checks, and retry."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from core.schemas import STATUS_AUTO_VERIFIED, ReceiptData
from core.utils import load_project_env, retry_with_backoff

logger = logging.getLogger(__name__)

TAB_REKAP = "Rekap_Transaksi"
TAB_DETAIL = "Detail_Item"
TAB_DASHBOARD = "Dashboard_Ringkasan"

REKAP_HEADERS: list[str] = [
    "Timestamp_Input",
    "ID_Transaksi",
    "Tanggal_Struk",
    "Nama_Merchant",
    "No_Referensi",
    "Kategori",
    "Subtotal",
    "Pajak_PPN",
    "Diskon",
    "Total_Bayar",
    "Metode_Bayar",
    "Status_Validasi",
]

DETAIL_HEADERS: list[str] = [
    "ID_Transaksi",
    "Tanggal_Struk",
    "Nama_Merchant",
    "Nama_Barang",
    "Qty",
    "Harga_Satuan",
    "Total_Harga_Item",
]

SHEETS_SCOPES: list[str] = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


class SheetsConfigError(RuntimeError):
    """Raised when Google Sheets or Service Account configuration is invalid."""


class DuplicateReceiptError(ValueError):
    """Raised when attempting to insert a receipt whose ID_Transaksi already exists."""

    def __init__(self, transaction_id: str, message: str | None = None) -> None:
        self.transaction_id = transaction_id
        super().__init__(
            message
            or f"Struk ini terindikasi sudah pernah diinput sebelumnya (ID_Transaksi: {transaction_id})."
        )


@dataclass
class SaveResult:
    """Outcome summary after writing a receipt to Google Sheets."""

    transaction_id: str
    timestamp_input: str
    items_written: int
    status_validasi: str
    is_duplicate_override: bool = False


def _is_retryable_sheets_error(exc: Exception) -> bool:
    """Return True if a Google Sheets / network error should be retried."""
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True

    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and status_code in {408, 429, 500, 502, 503, 504}:
        return True

    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in ("429", "quota", "rate limit", "500", "502", "503", "504", "timed out", "connection")
    )


def build_dashboard_rows() -> list[list[Any]]:
    """Return pre-built summary formulas for the Dashboard_Ringkasan tab."""
    return [
        ["RINGKASAN PENGELUARAN OTOMATIS (AI RECEIPT OCR)", "", ""],
        ["", "", ""],
        ["Metrik Utama", "Nilai", "Keterangan"],
        ["Total Transaksi Tercatat", f'=COUNTA({TAB_REKAP}!B2:B)', "Jumlah seluruh struk masuk"],
        ["Total Pengeluaran Keseluruhan", f'=SUM({TAB_REKAP}!J2:J)', "Akumulasi Total_Bayar"],
        [
            "Total Pengeluaran Bulan Berjalan",
            f'=SUMIFS({TAB_REKAP}!J2:J, {TAB_REKAP}!C2:C, ">="&TEXT(EOMONTH(TODAY(),-1)+1,"yyyy-mm-dd"), {TAB_REKAP}!C2:C, "<="&TEXT(EOMONTH(TODAY(),0),"yyyy-mm-dd"))',
            "Filter berdasarkan Tanggal_Struk bulan ini",
        ],
        ["", "", ""],
        ["Rekap Per Kategori", "Jumlah Transaksi", "Total Nominal"],
        [
            "Konsumsi",
            f'=COUNTIF({TAB_REKAP}!F2:F, A9)',
            f'=SUMIF({TAB_REKAP}!F2:F, A9, {TAB_REKAP}!J2:J)',
        ],
        [
            "Transportasi",
            f'=COUNTIF({TAB_REKAP}!F2:F, A10)',
            f'=SUMIF({TAB_REKAP}!F2:F, A10, {TAB_REKAP}!J2:J)',
        ],
        [
            "ATK & Perlengkapan",
            f'=COUNTIF({TAB_REKAP}!F2:F, A11)',
            f'=SUMIF({TAB_REKAP}!F2:F, A11, {TAB_REKAP}!J2:J)',
        ],
        [
            "Operasional & Utilitas",
            f'=COUNTIF({TAB_REKAP}!F2:F, A12)',
            f'=SUMIF({TAB_REKAP}!F2:F, A12, {TAB_REKAP}!J2:J)',
        ],
        [
            "Lain-lain",
            f'=COUNTIF({TAB_REKAP}!F2:F, A13)',
            f'=SUMIF({TAB_REKAP}!F2:F, A13, {TAB_REKAP}!J2:J)',
        ],
        ["", "", ""],
        ["Tren Pengeluaran Harian (QUERY)", "", ""],
        [f'=QUERY({TAB_REKAP}!C1:J, "SELECT C, COUNT(B), SUM(J) WHERE C IS NOT NULL GROUP BY C ORDER BY C DESC LABEL C \'Tanggal\', COUNT(B) \'Jumlah Struk\', SUM(J) \'Total Pengeluaran\'", 1)', "", ""],
    ]


class SheetsManager:
    """Manages Google Spreadsheet authentication, tab setup, duplicate checks, and writes."""

    def __init__(
        self,
        spreadsheet_id: str | None = None,
        service_account_file: str | Path | None = None,
        *,
        max_retries: int = 3,
        initial_delay: float = 1.0,
        spreadsheet: Any | None = None,
    ) -> None:
        load_project_env()
        self.spreadsheet_id = (
            spreadsheet_id if spreadsheet_id is not None else os.getenv("SPREADSHEET_ID", "")
        ).strip()
        sa_env = (
            os.getenv("SERVICE_ACCOUNT_FILE")
            or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
            or "service-account-key.json"
        )
        self.service_account_file = Path(
            service_account_file if service_account_file is not None else sa_env
        )
        self.max_retries = max_retries
        self.initial_delay = initial_delay
        self._spreadsheet = spreadsheet

    def _run_with_retry(self, operation_name: str, func: Any) -> Any:
        return retry_with_backoff(
            func,
            max_retries=self.max_retries,
            initial_delay=self.initial_delay,
            retryable_check=_is_retryable_sheets_error,
            logger=logger,
            operation_name=operation_name,
        )

    def _get_spreadsheet(self) -> Any:
        if self._spreadsheet is not None:
            return self._spreadsheet

        if not self.spreadsheet_id or self.spreadsheet_id == "your_google_spreadsheet_id_here":
            raise SheetsConfigError(
                "SPREADSHEET_ID belum dikonfigurasi. "
                "Tambahkan SPREADSHEET_ID di file .env atau environment variable."
            )

        if not self.service_account_file.is_file():
            raise SheetsConfigError(
                f"File kredensial Service Account tidak ditemukan: {self.service_account_file}. "
                "Unduh kunci JSON dari Google Cloud Console dan simpan sebagai service-account-key.json."
            )

        try:
            import gspread
            from google.oauth2.service_account import Credentials
        except ImportError as exc:
            raise ImportError(
                "Pustaka 'gspread' dan 'google-auth' belum terpasang. "
                "Jalankan: pip install -r requirements.txt"
            ) from exc

        def _connect() -> Any:
            creds = Credentials.from_service_account_file(
                str(self.service_account_file),
                scopes=SHEETS_SCOPES,
            )
            client = gspread.authorize(creds)
            return client.open_by_key(self.spreadsheet_id)

        self._spreadsheet = self._run_with_retry("Google Sheets Auth & Open", _connect)
        return self._spreadsheet

    def _get_or_create_worksheet(
        self,
        title: str,
        headers: list[str] | None = None,
        *,
        rows: int = 1000,
        cols: int = 15,
    ) -> tuple[Any, bool]:
        """Fetch worksheet by title, creating it (and writing headers if empty) when needed."""
        spreadsheet = self._get_spreadsheet()
        created = False

        try:
            worksheet = self._run_with_retry(
                f"Buka tab {title}",
                lambda: spreadsheet.worksheet(title),
            )
        except Exception as exc:
            # Handle both gspread.WorksheetNotFound and custom/mock equivalents
            if exc.__class__.__name__ != "WorksheetNotFound":
                raise
            worksheet = self._run_with_retry(
                f"Buat tab {title}",
                lambda: spreadsheet.add_worksheet(title=title, rows=rows, cols=max(cols, len(headers or []) or 5)),
            )
            created = True

        if headers:
            first_row = self._run_with_retry(
                f"Cek header {title}",
                lambda: worksheet.row_values(1),
            )
            if not first_row:
                self._run_with_retry(
                    f"Tulis header {title}",
                    lambda: worksheet.append_row(headers, value_input_option="USER_ENTERED"),
                )

        return worksheet, created

    def ensure_worksheets(self, *, create_dashboard: bool = True) -> dict[str, bool]:
        """Ensure Rekap_Transaksi, Detail_Item, and optionally Dashboard_Ringkasan exist.

        Returns:
            Mapping of worksheet name to whether it was newly created.
        """
        _, rekap_created = self._get_or_create_worksheet(
            TAB_REKAP,
            REKAP_HEADERS,
            cols=len(REKAP_HEADERS),
        )
        _, detail_created = self._get_or_create_worksheet(
            TAB_DETAIL,
            DETAIL_HEADERS,
            cols=len(DETAIL_HEADERS),
        )

        result = {
            TAB_REKAP: rekap_created,
            TAB_DETAIL: detail_created,
        }

        if create_dashboard:
            dashboard_ws, dash_created = self._get_or_create_worksheet(
                TAB_DASHBOARD,
                headers=None,
                rows=100,
                cols=8,
            )
            first_row = self._run_with_retry(
                f"Cek isi {TAB_DASHBOARD}",
                lambda: dashboard_ws.row_values(1),
            )
            if dash_created or not first_row:
                dashboard_rows = build_dashboard_rows()
                self._run_with_retry(
                    f"Inisialisasi rumus {TAB_DASHBOARD}",
                    lambda: dashboard_ws.append_rows(
                        dashboard_rows,
                        value_input_option="USER_ENTERED",
                    ),
                )
            result[TAB_DASHBOARD] = dash_created

        return result

    def get_existing_transaction_ids(self) -> set[str]:
        """Fetch all existing ID_Transaksi values from Rekap_Transaksi column B."""
        rekap_ws, _ = self._get_or_create_worksheet(
            TAB_REKAP,
            REKAP_HEADERS,
            cols=len(REKAP_HEADERS),
        )
        col_values: list[str] = self._run_with_retry(
            "Baca kolom ID_Transaksi",
            lambda: rekap_ws.col_values(2),
        )
        # Skip header row if present
        if col_values and col_values[0].strip() == "ID_Transaksi":
            col_values = col_values[1:]
        return {val.strip() for val in col_values if val and val.strip()}

    def is_duplicate(self, transaction_id: str) -> bool:
        """Check whether transaction_id already exists in Rekap_Transaksi."""
        return transaction_id.strip() in self.get_existing_transaction_ids()

    def save_receipt(
        self,
        receipt: ReceiptData,
        *,
        status_validasi: str = STATUS_AUTO_VERIFIED,
        allow_duplicate: bool = False,
        timestamp_input: str | None = None,
    ) -> SaveResult:
        """Append receipt summary to Rekap_Transaksi and line items to Detail_Item."""
        rekap_ws, _ = self._get_or_create_worksheet(
            TAB_REKAP,
            REKAP_HEADERS,
            cols=len(REKAP_HEADERS),
        )
        detail_ws, _ = self._get_or_create_worksheet(
            TAB_DETAIL,
            DETAIL_HEADERS,
            cols=len(DETAIL_HEADERS),
        )

        tx_id = receipt.transaction_id
        existing_ids = self.get_existing_transaction_ids()
        is_dup = tx_id in existing_ids
        if is_dup and not allow_duplicate:
            raise DuplicateReceiptError(tx_id)

        ts_str = timestamp_input or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rekap_row: list[Any] = [
            ts_str,
            tx_id,
            receipt.transaction_date,
            receipt.merchant_name,
            receipt.receipt_number,
            receipt.category.value,
            int(receipt.subtotal),
            int(receipt.tax_amount),
            int(receipt.discount_amount),
            int(receipt.grand_total),
            receipt.payment_method.value,
            status_validasi,
        ]

        self._run_with_retry(
            f"Append ke {TAB_REKAP}",
            lambda: rekap_ws.append_row(rekap_row, value_input_option="USER_ENTERED"),
        )

        detail_rows: list[list[Any]] = [
            [
                tx_id,
                receipt.transaction_date,
                receipt.merchant_name,
                item.item_name,
                item.quantity,
                int(item.unit_price),
                int(item.total_price),
            ]
            for item in receipt.items
        ]

        if detail_rows:
            self._run_with_retry(
                f"Append {len(detail_rows)} item ke {TAB_DETAIL}",
                lambda: detail_ws.append_rows(detail_rows, value_input_option="USER_ENTERED"),
            )

        logger.info(
            "Berhasil menyimpan transaksi %s (%s, Total: %d, %d item).",
            tx_id,
            receipt.merchant_name,
            receipt.grand_total,
            len(detail_rows),
        )
        return SaveResult(
            transaction_id=tx_id,
            timestamp_input=ts_str,
            items_written=len(detail_rows),
            status_validasi=status_validasi,
            is_duplicate_override=is_dup,
        )

    def get_recent_transactions(self, limit: int = 25) -> list[dict[str, Any]]:
        """Return the most recent records from Rekap_Transaksi (newest first)."""
        rekap_ws, _ = self._get_or_create_worksheet(
            TAB_REKAP,
            REKAP_HEADERS,
            cols=len(REKAP_HEADERS),
        )
        records: list[dict[str, Any]] = self._run_with_retry(
            f"Baca riwayat {TAB_REKAP}",
            lambda: rekap_ws.get_all_records(),
        )
        if not records:
            return []
        return list(reversed(records[-limit:]))
