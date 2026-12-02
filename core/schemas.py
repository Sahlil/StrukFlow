"""Pydantic v2 schemas, transaction hashing, and mathematical validation."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from enum import Enum
from pydantic import BaseModel, Field, field_validator


class ExpenseCategory(str, Enum):
    """Standard expense categories for receipt classification."""

    KONSUMSI = "Konsumsi"
    TRANSPORTASI = "Transportasi"
    ATK_PERLENGKAPAN = "ATK & Perlengkapan"
    OPERASIONAL_UTILITAS = "Operasional & Utilitas"
    LAIN_LAIN = "Lain-lain"


class PaymentMethod(str, Enum):
    """Standard payment methods recorded in Rekap_Transaksi."""

    TUNAI = "Tunai"
    QRIS = "QRIS"
    DEBIT = "Debit"
    KARTU_KREDIT = "Kartu Kredit"
    TRANSFER = "Transfer"
    LAINNYA = "Lainnya"


CATEGORY_OPTIONS: list[str] = [item.value for item in ExpenseCategory]
PAYMENT_METHOD_OPTIONS: list[str] = [item.value for item in PaymentMethod]

STATUS_AUTO_VERIFIED = "Auto-Verified"
STATUS_EDITED_BY_USER = "Edited by User"


class ReceiptItem(BaseModel):
    """Line item extracted from a receipt or invoice."""

    item_name: str = Field(
        ...,
        description="Nama barang atau jasa yang tertera pada struk.",
    )
    quantity: float = Field(
        default=1.0,
        description="Jumlah barang yang dibeli (boleh desimal, misal 1.5).",
    )
    unit_price: int = Field(
        default=0,
        description="Harga satuan barang dalam bilangan bulat (tanpa pemisah ribuan).",
    )
    total_price: int = Field(
        default=0,
        description="Total harga item (quantity * unit_price) dalam bilangan bulat.",
    )

    @field_validator("item_name")
    @classmethod
    def _clean_item_name(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned or "Item Tanpa Nama"


class ReceiptData(BaseModel):
    """Structured JSON schema enforced on Gemini API responses."""

    merchant_name: str = Field(
        ...,
        description="Nama toko, restoran, atau penyedia jasa.",
    )
    transaction_date: str = Field(
        ...,
        description="Tanggal transaksi pada struk dengan format YYYY-MM-DD.",
    )
    receipt_number: str = Field(
        default="",
        description="Nomor struk atau nomor invoice jika tersedia; string kosong jika tidak ada.",
    )
    category: ExpenseCategory = Field(
        default=ExpenseCategory.LAIN_LAIN,
        description=(
            "Kategori pengeluaran: 'Konsumsi', 'Transportasi', "
            "'ATK & Perlengkapan', 'Operasional & Utilitas', atau 'Lain-lain'."
        ),
    )
    items: list[ReceiptItem] = Field(
        default_factory=list,
        description="Daftar rincian item yang dibeli pada struk.",
    )
    subtotal: int = Field(
        default=0,
        description="Total harga sebelum pajak dan diskon dalam bilangan bulat.",
    )
    tax_amount: int = Field(
        default=0,
        description="Nominal pajak (PPN / PB1 / service tax) dalam bilangan bulat.",
    )
    discount_amount: int = Field(
        default=0,
        description="Nominal potongan harga atau diskon dalam bilangan bulat positif.",
    )
    grand_total: int = Field(
        ...,
        description="Nominal akhir yang dibayarkan dalam bilangan bulat.",
    )
    payment_method: PaymentMethod = Field(
        default=PaymentMethod.LAINNYA,
        description=(
            "Metode pembayaran: 'Tunai', 'QRIS', 'Debit', 'Kartu Kredit', "
            "'Transfer', atau 'Lainnya'."
        ),
    )
    confidence_notes: str = Field(
        default="",
        description="Catatan singkat mengenai keterbacaan teks struk atau bagian yang meragukan.",
    )

    @field_validator("merchant_name")
    @classmethod
    def _clean_merchant_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("merchant_name tidak boleh kosong.")
        return cleaned

    @field_validator("transaction_date")
    @classmethod
    def _normalize_transaction_date(cls, value: str) -> str:
        raw = value.strip()
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        try:
            return date.fromisoformat(raw[:10]).strftime("%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(
                f"Format transaction_date '{raw}' tidak valid. Gunakan YYYY-MM-DD."
            ) from exc

    @field_validator("receipt_number", "confidence_notes", mode="before")
    @classmethod
    def _none_to_empty_str(cls, value: str | None) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @property
    def transaction_id(self) -> str:
        """Compute deterministic MD5 transaction ID for duplicate prevention."""
        return generate_transaction_id(
            merchant_name=self.merchant_name,
            transaction_date=self.transaction_date,
            grand_total=self.grand_total,
        )


def generate_transaction_id(
    merchant_name: str,
    transaction_date: str,
    grand_total: int | float,
) -> str:
    """Generate MD5 hash from merchant_name, transaction_date, and grand_total."""
    payload = f"{merchant_name.strip()}_{transaction_date.strip()}_{int(round(grand_total))}"
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


class MathValidationResult(BaseModel):
    """Result of internal mathematical cross-checks on an extracted receipt."""

    is_valid: bool
    expected_total: int
    total_difference: int
    items_sum: int
    items_difference: int
    warnings: list[str] = Field(default_factory=list)


def validate_receipt_math(
    receipt: ReceiptData,
    *,
    tolerance: int = 5,
) -> MathValidationResult:
    """Validate internal receipt math (Subtotal + Tax - Discount ~= Grand Total & items sum).

    Args:
        receipt: Parsed receipt data.
        tolerance: Allowed rounding difference in currency units (default: 5).

    Returns:
        MathValidationResult containing discrepancy details and human-readable warnings.
    """
    warnings: list[str] = []

    expected_total = receipt.subtotal + receipt.tax_amount - receipt.discount_amount
    total_difference = receipt.grand_total - expected_total

    if abs(total_difference) > tolerance:
        warnings.append(
            f"Selisih total terdeteksi: Subtotal ({receipt.subtotal:,}) + Pajak ({receipt.tax_amount:,}) "
            f"- Diskon ({receipt.discount_amount:,}) = {expected_total:,}, "
            f"sedangkan Total Bayar tercatat {receipt.grand_total:,} "
            f"(selisih {total_difference:+,})."
        )

    items_sum = sum(item.total_price for item in receipt.items)
    items_difference = 0
    if receipt.items:
        if receipt.subtotal > 0:
            items_difference = receipt.subtotal - items_sum
            if abs(items_difference) > tolerance:
                warnings.append(
                    f"Jumlah total rincian item ({items_sum:,}) tidak sama dengan Subtotal "
                    f"({receipt.subtotal:,}, selisih {items_difference:+,})."
                )

        for idx, item in enumerate(receipt.items, start=1):
            expected_item_total = int(round(item.quantity * item.unit_price))
            item_diff = item.total_price - expected_item_total
            if abs(item_diff) > tolerance:
                warnings.append(
                    f"Baris item #{idx} '{item.item_name}': Qty ({item.quantity:g}) x "
                    f"Harga Satuan ({item.unit_price:,}) = {expected_item_total:,}, "
                    f"tertulis {item.total_price:,}."
                )

    return MathValidationResult(
        is_valid=len(warnings) == 0,
        expected_total=expected_total,
        total_difference=total_difference,
        items_sum=items_sum,
        items_difference=items_difference,
        warnings=warnings,
    )
