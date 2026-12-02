"""Gemini multimodal extractor using Google GenAI SDK and Structured Outputs."""

from __future__ import annotations

import logging
import os
from datetime import date
from pathlib import Path
from typing import Any

from core.schemas import ReceiptData
from core.utils import get_mime_type, load_project_env, retry_with_backoff

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

EXTRACTION_SYSTEM_INSTRUCTION = """
Anda adalah sistem ekstraksi data kuitansi, struk belanja, dan invoice berbahasa Indonesia maupun Inggris yang sangat teliti.
Tugas Anda adalah membaca gambar atau dokumen PDF secara langsung dan mengembalikan JSON yang 100% sesuai skema yang diberikan.

Aturan ekstraksi:
1. merchant_name: Nama toko, restoran, merchant, atau penyedia jasa utama pada header struk.
2. transaction_date: Tanggal transaksi dalam format YYYY-MM-DD. Jika tahun tidak tertulis jelas, gunakan tahun saat ini dan catat di confidence_notes.
3. receipt_number: Nomor struk/bon/invoice/referensi jika tertera; kosongkan ("") jika tidak ada.
4. category: Pilih tepat satu kategori paling relevan:
   - "Konsumsi": makanan, minuman, restoran, kafe, minimarket bahan pangan, jamuan rapat.
   - "Transportasi": BBM/SPBU, parkir, tol, taksi/ojek online, tiket transportasi.
   - "ATK & Perlengkapan": kertas, tinta, alat tulis, perlengkapan kantor.
   - "Operasional & Utilitas": pulsa, paket data, internet, listrik, air, kurir/ekspedisi, servis rutin.
   - "Lain-lain": pengeluaran lain yang tidak masuk empat kategori di atas.
5. items: Daftar semua barang/jasa. Pastikan quantity bisa bernilai desimal (misal 1.5 kg) dan semua harga dalam bilangan bulat (integer tanpa titik/koma pemisah ribuan, misal Rp 15.000 -> 15000).
6. subtotal, tax_amount, discount_amount, grand_total: Nominal bilangan bulat dalam satuan mata uang utama (IDR). Jika subtotal tidak tertera eksplisit di struk, hitung dari jumlah total harga item atau grand_total - tax_amount + discount_amount. discount_amount selalu bernilai non-negatif (>= 0).
7. payment_method: Pilih salah satu dari "Tunai", "QRIS", "Debit", "Kartu Kredit", "Transfer", atau "Lainnya".
8. confidence_notes: Jelaskan singkat tingkat kejelasan teks atau bagian yang buram/terpotong jika ada.
""".strip()


class GeminiConfigError(RuntimeError):
    """Raised when Gemini API configuration is missing or invalid."""


def _is_retryable_gemini_error(exc: Exception) -> bool:
    """Return True if the Gemini exception is likely transient (rate limit, 5xx, network)."""
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True

    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(status_code, int) and status_code in {408, 429, 500, 502, 503, 504}:
        return True

    msg = str(exc).lower()
    transient_markers = (
        "429",
        "resource_exhausted",
        "rate limit",
        "quota",
        "500",
        "502",
        "503",
        "504",
        "unavailable",
        "timed out",
        "timeout",
        "connection",
        "temporarily",
    )
    return any(marker in msg for marker in transient_markers)


class GeminiReceiptExtractor:
    """Extracts structured ReceiptData from receipt images or PDFs via Gemini API."""

    def __init__(
        self,
        api_key: str | None = None,
        model_name: str | None = None,
        *,
        max_retries: int = 3,
        initial_delay: float = 1.5,
        client: Any | None = None,
    ) -> None:
        load_project_env()
        self.api_key = (
            api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        ).strip()
        resolved_model = (
            model_name if model_name is not None else os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        ).strip()
        self.model_name = resolved_model or DEFAULT_GEMINI_MODEL
        self.max_retries = max_retries
        self.initial_delay = initial_delay
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client

        if not self.api_key or self.api_key == "your_gemini_api_key_here":
            raise GeminiConfigError(
                "GEMINI_API_KEY belum dikonfigurasi. "
                "Tambahkan GEMINI_API_KEY di file .env atau environment variable."
            )

        try:
            from google import genai
        except ImportError as exc:
            raise ImportError(
                "Pustaka 'google-genai' belum terpasang. Jalankan: pip install -r requirements.txt"
            ) from exc

        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def extract_from_file(self, file_path: str | Path) -> ReceiptData:
        """Read a local image or PDF receipt and extract structured data."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"File struk tidak ditemukan: {path}")

        mime_type = get_mime_type(path)
        data = path.read_bytes()
        if not data:
            raise ValueError(f"File struk kosong (0 byte): {path}")

        logger.info("Mengekstrak struk '%s' (%s, %d bytes)...", path.name, mime_type, len(data))
        return self.extract_from_bytes(data=data, mime_type=mime_type)

    def extract_from_bytes(self, data: bytes, mime_type: str) -> ReceiptData:
        """Extract structured ReceiptData from raw file bytes and MIME type."""
        if not data:
            raise ValueError("Data file struk kosong.")

        client = self._get_client()

        from google.genai import types

        today_str = date.today().strftime("%Y-%m-%d")
        prompt = (
            f"Ekstrak seluruh informasi transaksi dari struk/invoice terlampir ke dalam format JSON terstruktur. "
            f"Tanggal hari ini sebagai referensi jika tahun pada struk terpotong adalah {today_str}."
        )

        def _invoke() -> Any:
            return client.models.generate_content(
                model=self.model_name,
                contents=[
                    prompt,
                    types.Part.from_bytes(data=data, mime_type=mime_type),
                ],
                config=types.GenerateContentConfig(
                    system_instruction=EXTRACTION_SYSTEM_INSTRUCTION,
                    response_mime_type="application/json",
                    response_schema=ReceiptData,
                    temperature=0.1,
                ),
            )

        response = retry_with_backoff(
            _invoke,
            max_retries=self.max_retries,
            initial_delay=self.initial_delay,
            retryable_check=_is_retryable_gemini_error,
            logger=logger,
            operation_name=f"Gemini API ({self.model_name})",
        )

        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, ReceiptData):
            return parsed
        if parsed is not None:
            return ReceiptData.model_validate(parsed)

        raw_text = getattr(response, "text", None)
        if not raw_text:
            raise ValueError("Respons dari Gemini API kosong dan tidak memiliki hasil terstruktur.")

        return ReceiptData.model_validate_json(raw_text)
