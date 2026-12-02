"""Unit tests for core.sheets_manager using in-memory worksheet fakes."""

from __future__ import annotations

import unittest

from core.schemas import (
    STATUS_AUTO_VERIFIED,
    STATUS_EDITED_BY_USER,
    ExpenseCategory,
    PaymentMethod,
    ReceiptData,
    ReceiptItem,
)
from core.sheets_manager import (
    DETAIL_HEADERS,
    REKAP_HEADERS,
    TAB_DASHBOARD,
    TAB_DETAIL,
    TAB_REKAP,
    DuplicateReceiptError,
    SheetsConfigError,
    SheetsManager,
)


class WorksheetNotFound(Exception):
    pass


class FakeWorksheet:
    def __init__(self, title: str) -> None:
        self.title = title
        self.rows: list[list] = []

    def row_values(self, row_idx: int) -> list:
        if 1 <= row_idx <= len(self.rows):
            return list(self.rows[row_idx - 1])
        return []

    def col_values(self, col_idx: int) -> list:
        values = []
        for row in self.rows:
            if col_idx - 1 < len(row):
                values.append(str(row[col_idx - 1]))
            else:
                values.append("")
        return values

    def append_row(self, row: list, value_input_option: str = "USER_ENTERED") -> None:
        self.rows.append(list(row))

    def append_rows(self, rows: list[list], value_input_option: str = "USER_ENTERED") -> None:
        for row in rows:
            self.rows.append(list(row))

    def get_all_records(self) -> list[dict]:
        if len(self.rows) < 2:
            return []
        headers = self.rows[0]
        records = []
        for row in self.rows[1:]:
            records.append(dict(zip(headers, row)))
        return records


class FakeSpreadsheet:
    def __init__(self) -> None:
        self.sheets: dict[str, FakeWorksheet] = {}

    def worksheet(self, title: str) -> FakeWorksheet:
        if title not in self.sheets:
            raise WorksheetNotFound(title)
        return self.sheets[title]

    def add_worksheet(self, title: str, rows: int = 100, cols: int = 10) -> FakeWorksheet:
        ws = FakeWorksheet(title)
        self.sheets[title] = ws
        return ws


class TestSheetsManager(unittest.TestCase):
    def _sample_receipt(self) -> ReceiptData:
        return ReceiptData(
            merchant_name="Toko ATK Maju",
            transaction_date="2026-12-02",
            receipt_number="ATK-100",
            category=ExpenseCategory.ATK_PERLENGKAPAN,
            items=[
                ReceiptItem(item_name="Kertas A4", quantity=2, unit_price=50000, total_price=100000),
                ReceiptItem(item_name="Tinta Printer", quantity=1, unit_price=90000, total_price=90000),
            ],
            subtotal=190000,
            tax_amount=0,
            discount_amount=10000,
            grand_total=180000,
            payment_method=PaymentMethod.TRANSFER,
        )

    def test_missing_config_raises_error(self) -> None:
        mgr = SheetsManager(spreadsheet_id="", service_account_file="nonexistent.json")
        with self.assertRaises(SheetsConfigError):
            mgr.ensure_worksheets()

    def test_ensure_worksheets_creates_all_three_tabs_with_headers(self) -> None:
        fake_ss = FakeSpreadsheet()
        mgr = SheetsManager(spreadsheet=fake_ss)
        created = mgr.ensure_worksheets(create_dashboard=True)

        self.assertEqual(
            created,
            {TAB_REKAP: True, TAB_DETAIL: True, TAB_DASHBOARD: True},
        )
        self.assertEqual(fake_ss.sheets[TAB_REKAP].rows[0], REKAP_HEADERS)
        self.assertEqual(fake_ss.sheets[TAB_DETAIL].rows[0], DETAIL_HEADERS)
        self.assertGreater(len(fake_ss.sheets[TAB_DASHBOARD].rows), 5)

    def test_save_receipt_and_duplicate_detection(self) -> None:
        fake_ss = FakeSpreadsheet()
        mgr = SheetsManager(spreadsheet=fake_ss)
        receipt = self._sample_receipt()

        res = mgr.save_receipt(
            receipt,
            status_validasi=STATUS_AUTO_VERIFIED,
            timestamp_input="2026-12-02 10:45:00",
        )
        self.assertEqual(res.transaction_id, receipt.transaction_id)
        self.assertEqual(res.items_written, 2)
        self.assertTrue(mgr.is_duplicate(receipt.transaction_id))

        # Rekap has header + 1 transaction row; Detail has header + 2 items
        self.assertEqual(len(fake_ss.sheets[TAB_REKAP].rows), 2)
        self.assertEqual(len(fake_ss.sheets[TAB_DETAIL].rows), 3)

        # Duplicate insert rejected by default
        with self.assertRaises(DuplicateReceiptError):
            mgr.save_receipt(receipt)

        # Override allowed when explicitly requested
        res_dup = mgr.save_receipt(
            receipt,
            status_validasi=STATUS_EDITED_BY_USER,
            allow_duplicate=True,
        )
        self.assertTrue(res_dup.is_duplicate_override)
        self.assertEqual(len(fake_ss.sheets[TAB_REKAP].rows), 3)


if __name__ == "__main__":
    unittest.main()
