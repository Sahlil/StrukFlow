"""Unit tests for core.gemini_extractor with mocked google-genai client."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from core.gemini_extractor import GeminiConfigError, GeminiReceiptExtractor
from core.schemas import ExpenseCategory, PaymentMethod, ReceiptData


class TestGeminiExtractor(unittest.TestCase):
    def _sample_receipt(self) -> ReceiptData:
        return ReceiptData(
            merchant_name="Warung Kopi Nusantara",
            transaction_date="2026-12-02",
            receipt_number="WK-001",
            category=ExpenseCategory.KONSUMSI,
            items=[],
            subtotal=25000,
            tax_amount=2500,
            discount_amount=0,
            grand_total=27500,
            payment_method=PaymentMethod.QRIS,
            confidence_notes="Jelas",
        )

    def test_missing_api_key_raises_config_error(self) -> None:
        extractor = GeminiReceiptExtractor(api_key="", client=None)
        with self.assertRaises(GeminiConfigError):
            extractor.extract_from_bytes(b"fake-image", "image/jpeg")

    def test_extract_from_file_uses_parsed_result_and_retries_429(self) -> None:
        expected = self._sample_receipt()
        fake_models = MagicMock()
        fake_models.generate_content.side_effect = [
            RuntimeError("429 RESOURCE_EXHAUSTED"),
            SimpleNamespace(parsed=expected, text=None),
        ]
        fake_client = SimpleNamespace(models=fake_models)

        extractor = GeminiReceiptExtractor(
            api_key="test-key",
            max_retries=2,
            initial_delay=0.0,
            client=fake_client,
        )

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "struk.png"
            img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            result = extractor.extract_from_file(img_path)

        self.assertEqual(result.merchant_name, "Warung Kopi Nusantara")
        self.assertEqual(result.grand_total, 27500)
        self.assertEqual(fake_models.generate_content.call_count, 2)

    def test_extract_falls_back_to_json_text_when_parsed_is_none(self) -> None:
        expected = self._sample_receipt()
        fake_models = MagicMock()
        fake_models.generate_content.return_value = SimpleNamespace(
            parsed=None,
            text=expected.model_dump_json(),
        )
        fake_client = SimpleNamespace(models=fake_models)

        extractor = GeminiReceiptExtractor(
            api_key="test-key",
            max_retries=0,
            client=fake_client,
        )
        result = extractor.extract_from_bytes(b"%PDF-1.4...", "application/pdf")
        self.assertEqual(result.transaction_id, expected.transaction_id)


if __name__ == "__main__":
    unittest.main()
