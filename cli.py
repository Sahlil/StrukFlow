"""CLI entrypoint (Fase 1 MVP) for extracting receipts and saving to Google Sheets."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from core.gemini_extractor import GeminiReceiptExtractor
from core.schemas import STATUS_AUTO_VERIFIED, validate_receipt_math
from core.sheets_manager import DuplicateReceiptError, SheetsManager
from core.utils import load_project_env


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated Invoice & Receipt OCR Extractor (CLI Mode)",
    )
    parser.add_argument(
        "file_path",
        nargs="?",
        help="Path ke file gambar struk (.jpg, .png, .webp) atau dokumen (.pdf).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Hanya jalankan ekstraksi Gemini dan validasi tanpa menyimpan ke Google Sheets.",
    )
    parser.add_argument(
        "--allow-duplicate",
        action="store_true",
        help="Tetap simpan ke Google Sheets meskipun ID_Transaksi sudah ada.",
    )
    parser.add_argument(
        "--setup-sheets",
        action="store_true",
        help="Inisialisasi/verifikasi tab Rekap_Transaksi, Detail_Item, dan Dashboard_Ringkasan.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Cetak hasil ekstraksi dalam format JSON lengkap.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_project_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.setup_sheets and not args.file_path:
        parser.print_help()
        return 1

    if args.setup_sheets:
        sheets = SheetsManager()
        created_map = sheets.ensure_worksheets(create_dashboard=True)
        for tab_name, created in created_map.items():
            status = "dibuat baru" if created else "sudah tersedia"
            print(f"[Sheets] Tab '{tab_name}': {status}")
        if not args.file_path:
            return 0

    receipt_path = Path(args.file_path)
    extractor = GeminiReceiptExtractor()
    receipt = extractor.extract_from_file(receipt_path)
    math_result = validate_receipt_math(receipt)

    if args.output_json:
        print(receipt.model_dump_json(indent=2))
    else:
        print("\n=== HASIL EKSTRAKSI STRUK ===")
        print(f"ID Transaksi : {receipt.transaction_id}")
        print(f"Merchant     : {receipt.merchant_name}")
        print(f"Tanggal      : {receipt.transaction_date}")
        print(f"No Referensi : {receipt.receipt_number or '-'}")
        print(f"Kategori     : {receipt.category.value}")
        print(f"Metode Bayar : {receipt.payment_method.value}")
        print(f"Subtotal     : Rp {receipt.subtotal:,}")
        print(f"Pajak (PPN)  : Rp {receipt.tax_amount:,}")
        print(f"Diskon       : Rp {receipt.discount_amount:,}")
        print(f"Total Bayar  : Rp {receipt.grand_total:,}")
        print(f"Jumlah Item  : {len(receipt.items)}")
        for idx, item in enumerate(receipt.items, start=1):
            print(
                f"  {idx}. {item.item_name} | Qty: {item.quantity:g} x "
                f"Rp {item.unit_price:,} = Rp {item.total_price:,}"
            )
        if receipt.confidence_notes:
            print(f"Catatan AI   : {receipt.confidence_notes}")

    if not math_result.is_valid:
        print("\n[PERINGATAN VALIDASI MATEMATIS]")
        for warn in math_result.warnings:
            print(f"  - {warn}")

    if args.dry_run:
        print("\n[Dry Run] Data tidak dikirim ke Google Sheets.")
        return 0

    sheets = SheetsManager()
    sheets.ensure_worksheets(create_dashboard=True)
    try:
        result = sheets.save_receipt(
            receipt,
            status_validasi=STATUS_AUTO_VERIFIED,
            allow_duplicate=args.allow_duplicate,
        )
    except DuplicateReceiptError as exc:
        print(f"\n[DUPLIKAT] {exc}", file=sys.stderr)
        print("Gunakan --allow-duplicate jika tetap ingin menyimpan.", file=sys.stderr)
        return 2

    print(
        f"\n[SUKSES] Tersimpan ke Google Sheets! "
        f"ID={result.transaction_id}, Item={result.items_written}, Status={result.status_validasi}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
