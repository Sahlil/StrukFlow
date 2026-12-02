"""Unit tests for core.schemas and core.utils."""

from __future__ import annotations

import hashlib
import unittest

from core.schemas import (
    ExpenseCategory,
    PaymentMethod,
    ReceiptData,
    ReceiptItem,
    generate_transaction_id,
    validate_receipt_math,
)
from core.utils import get_mime_type, is_supported_receipt_file, retry_with_backoff


class TestUtils(unittest.TestCase):
    def test_get_mime_type_supported(self) -> None:
        self.assertEqual(get_mime_type("struk.JPG"), "image/jpeg")
        self.assertEqual(get_mime_type("struk.jpeg"), "image/jpeg")
        self.assertEqual(get_mime_type("struk.png"), "image/png")
        self.assertEqual(get_mime_type("struk.webp"), "image/webp")
        self.assertEqual(get_mime_type("invoice.pdf"), "application/pdf")

    def test_get_mime_type_unsupported(self) -> None:
        with self.assertRaises(ValueError):
            get_mime_type("notes.txt")
        self.assertFalse(is_supported_receipt_file("notes.txt"))
        self.assertTrue(is_supported_receipt_file("receipt.pdf"))

    def test_retry_with_backoff_retries_transient_error(self) -> None:
        attempts = {"count": 0}

        def flaky() -> str:
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise TimeoutError("transient timeout")
            return "ok"

        result = retry_with_backoff(flaky, max_retries=3, initial_delay=0.0)
        self.assertEqual(result, "ok")
        self.assertEqual(attempts["count"], 3)

    def test_retry_with_backoff_does_not_retry_non_retryable(self) -> None:
        attempts = {"count": 0}

        def bad_input() -> str:
            attempts["count"] += 1
            raise ValueError("bad request")

        with self.assertRaises(ValueError):
            retry_with_backoff(bad_input, max_retries=3, initial_delay=0.0)
        self.assertEqual(attempts["count"], 1)


class TestSchemas(unittest.TestCase):
    def _sample_receipt(self, **overrides) -> ReceiptData:
        payload = {
            "merchant_name": "PT Sumber Alfaria Trijaya Tbk",
            "transaction_date": "2026-12-02",
            "receipt_number": "INV-20261202-8841",
            "category": ExpenseCategory.KONSUMSI,
            "items": [
                ReceiptItem(
                    item_name="Kopi Susu 250ml",
                    quantity=2,
                    unit_price=7500,
                    total_price=15000,
                ),
                ReceiptItem(
                    item_name="Roti Tawar Kupas",
                    quantity=1,
                    unit_price=16500,
                    total_price=16500,
                ),
            ],
            "subtotal": 31500,
            "tax_amount": 3465,
            "discount_amount": 0,
            "grand_total": 34965,
            "payment_method": PaymentMethod.QRIS,
            "confidence_notes": "Teks terbaca sangat jelas",
        }
        payload.update(overrides)
        return ReceiptData(**payload)

    def test_transaction_id_matches_md5_spec(self) -> None:
        receipt = self._sample_receipt()
        expected = hashlib.md5(
            "PT Sumber Alfaria Trijaya Tbk_2026-12-02_34965".encode("utf-8")
        ).hexdigest()
        self.assertEqual(receipt.transaction_id, expected)
        self.assertEqual(
            generate_transaction_id("PT Sumber Alfaria Trijaya Tbk", "2026-12-02", 34965),
            expected,
        )

    def test_date_normalization(self) -> None:
        receipt = self._sample_receipt(transaction_date="02/12/2026")
        self.assertEqual(receipt.transaction_date, "2026-12-02")

        with self.assertRaises(ValueError):
            self._sample_receipt(transaction_date="tanggal-tidak-valid")

    def test_validate_receipt_math_passes_for_consistent_receipt(self) -> None:
        receipt = self._sample_receipt()
        res = validate_receipt_math(receipt)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.expected_total, 34965)
        self.assertEqual(res.total_difference, 0)
        self.assertEqual(res.items_sum, 31500)
        self.assertEqual(res.warnings, [])

    def test_validate_receipt_math_warns_on_mismatch(self) -> None:
        receipt = self._sample_receipt(grand_total=36000)
        res = validate_receipt_math(receipt)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.total_difference, 1035)
        self.assertTrue(any("Selisih total terdeteksi" in w for w in res.warnings))


if __name__ == "__main__":
    unittest.main()
