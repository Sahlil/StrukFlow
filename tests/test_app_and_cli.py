"""Unit tests for app.py helper functions and cli.py argument/flow handling."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from app import dataframe_to_items, items_to_dataframe, receipt_was_edited
from cli import main as cli_main
from core.schemas import ExpenseCategory, PaymentMethod, ReceiptData, ReceiptItem
from core.sheets_manager import DuplicateReceiptError, SaveResult


class TestAppHelpers(unittest.TestCase):
    def _sample_receipt(self) -> ReceiptData:
        return ReceiptData(
            merchant_name="Kafe Senja",
            transaction_date="2026-12-02",
            receipt_number="KS-12",
            category=ExpenseCategory.KONSUMSI,
            items=[
                ReceiptItem(item_name="Latte", quantity=2, unit_price=25000, total_price=50000),
            ],
            subtotal=50000,
            tax_amount=5000,
            discount_amount=0,
            grand_total=55000,
            payment_method=PaymentMethod.QRIS,
        )

    def test_dataframe_round_trip(self) -> None:
        receipt = self._sample_receipt()
        df = items_to_dataframe(receipt.items)
        self.assertEqual(list(df.columns), ["Nama_Barang", "Qty", "Harga_Satuan", "Total_Harga_Item"])
        parsed_items = dataframe_to_items(df)
        self.assertEqual(parsed_items, receipt.items)

        empty_df = pd.DataFrame(columns=["Nama_Barang", "Qty", "Harga_Satuan", "Total_Harga_Item"])
        self.assertEqual(dataframe_to_items(empty_df), [])

    def test_receipt_was_edited_detection(self) -> None:
        orig = self._sample_receipt()
        same = orig.model_copy(deep=True)
        edited = orig.model_copy(deep=True)
        edited.grand_total = 60000

        self.assertFalse(receipt_was_edited(orig, same))
        self.assertTrue(receipt_was_edited(orig, edited))


class TestCli(unittest.TestCase):
    def _sample_receipt(self) -> ReceiptData:
        return ReceiptData(
            merchant_name="Kafe Senja",
            transaction_date="2026-12-02",
            category=ExpenseCategory.KONSUMSI,
            subtotal=50000,
            tax_amount=5000,
            discount_amount=0,
            grand_total=55000,
            payment_method=PaymentMethod.QRIS,
        )

    def test_cli_dry_run_json(self) -> None:
        sample = self._sample_receipt()
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "struk.jpg"
            img.write_bytes(b"jpeg")
            with patch("cli.GeminiReceiptExtractor.extract_from_file", return_value=sample):
                code = cli_main([str(img), "--dry-run", "--json"])
        self.assertEqual(code, 0)

    def test_cli_duplicate_returns_exit_code_2(self) -> None:
        sample = self._sample_receipt()
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "struk.jpg"
            img.write_bytes(b"jpeg")
            with (
                patch("cli.GeminiReceiptExtractor.extract_from_file", return_value=sample),
                patch("cli.SheetsManager.ensure_worksheets", return_value={}),
                patch(
                    "cli.SheetsManager.save_receipt",
                    side_effect=DuplicateReceiptError(sample.transaction_id),
                ),
            ):
                code = cli_main([str(img)])
        self.assertEqual(code, 2)

    def test_cli_save_success(self) -> None:
        sample = self._sample_receipt()
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "struk.jpg"
            img.write_bytes(b"jpeg")
            with (
                patch("cli.GeminiReceiptExtractor.extract_from_file", return_value=sample),
                patch("cli.SheetsManager.ensure_worksheets", return_value={}),
                patch(
                    "cli.SheetsManager.save_receipt",
                    return_value=SaveResult(
                        transaction_id=sample.transaction_id,
                        timestamp_input="2026-12-02 10:55:00",
                        items_written=0,
                        status_validasi="Auto-Verified",
                    ),
                ),
            ):
                code = cli_main([str(img)])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
