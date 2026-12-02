"""Unit tests for Google Drive receipt processing."""

from __future__ import annotations

import unittest

from core.drive_manager import DriveReceiptFile
from core.schemas import ExpenseCategory, PaymentMethod, ReceiptData
from core.sheets_manager import DuplicateReceiptError, SaveResult
from watcher import process_drive_file, process_drive_files


class FakeExtractor:
    def __init__(self, receipt: ReceiptData | None = None, fail: Exception | None = None) -> None:
        self.receipt = receipt
        self.fail = fail
        self.extracted: list[tuple[bytes, str]] = []

    def extract_from_bytes(self, data: bytes, mime_type: str) -> ReceiptData:
        self.extracted.append((data, mime_type))
        if self.fail is not None:
            raise self.fail
        assert self.receipt is not None
        return self.receipt


class FakeDrive:
    def __init__(self) -> None:
        self.moved: list[tuple[str, tuple[str, ...], str]] = []

    def download_file(self, file_id: str) -> bytes:
        return f"bytes:{file_id}".encode()

    def move_file(
        self,
        file_id: str,
        current_parents: tuple[str, ...],
        destination_folder_id: str,
    ) -> None:
        self.moved.append((file_id, current_parents, destination_folder_id))


class FakeSheets:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.saved: list[ReceiptData] = []

    def save_receipt(
        self,
        receipt: ReceiptData,
        *,
        status_validasi: str = "Auto-Verified",
        allow_duplicate: bool = False,
        timestamp_input: str | None = None,
    ) -> SaveResult:
        if self.fail is not None:
            raise self.fail
        self.saved.append(receipt)
        return SaveResult(
            transaction_id=receipt.transaction_id,
            timestamp_input="2026-12-02 10:50:00",
            items_written=len(receipt.items),
            status_validasi=status_validasi,
        )


class TestDriveWatcher(unittest.TestCase):
    def setUp(self) -> None:
        self.drive_file = DriveReceiptFile("receipt-1", "bensin.jpg", ("intake",))
        self.archive_folders = {"processed": "processed-folder", "failed": "failed-folder"}

    def _sample_receipt(self) -> ReceiptData:
        return ReceiptData(
            merchant_name="SPBU Pertamina",
            transaction_date="2026-12-02",
            category=ExpenseCategory.TRANSPORTASI,
            subtotal=50000,
            tax_amount=0,
            discount_amount=0,
            grand_total=50000,
            payment_method=PaymentMethod.QRIS,
        )

    def test_process_drive_file_saves_and_moves_receipt_to_processed(self) -> None:
        drive = FakeDrive()
        extractor = FakeExtractor(receipt=self._sample_receipt())
        sheets = FakeSheets()

        ok = process_drive_file(
            self.drive_file,
            drive_manager=drive,
            archive_folders=self.archive_folders,
            extractor=extractor,
            sheets_manager=sheets,
        )

        self.assertTrue(ok)
        self.assertEqual(extractor.extracted, [(b"bytes:receipt-1", "image/jpeg")])
        self.assertEqual(len(sheets.saved), 1)
        self.assertEqual(drive.moved, [("receipt-1", ("intake",), "processed-folder")])

    def test_process_drive_file_moves_duplicate_to_failed(self) -> None:
        drive = FakeDrive()

        ok = process_drive_file(
            self.drive_file,
            drive_manager=drive,
            archive_folders=self.archive_folders,
            extractor=FakeExtractor(receipt=self._sample_receipt()),
            sheets_manager=FakeSheets(fail=DuplicateReceiptError("duplicate-id")),
        )

        self.assertFalse(ok)
        self.assertEqual(drive.moved, [("receipt-1", ("intake",), "failed-folder")])

    def test_process_drive_files_reports_batch_counts(self) -> None:
        files = [
            self.drive_file,
            DriveReceiptFile("receipt-2", "receipt.pdf", ("intake",)),
        ]
        drive = FakeDrive()
        extractor = FakeExtractor(receipt=self._sample_receipt())
        sheets = FakeSheets()

        result = process_drive_files(
            files,
            drive_manager=drive,
            archive_folders=self.archive_folders,
            extractor=extractor,
            sheets_manager=sheets,
        )

        self.assertEqual(result, (2, 0))
        self.assertEqual([mime for _, mime in extractor.extracted], ["image/jpeg", "application/pdf"])


if __name__ == "__main__":
    unittest.main()
