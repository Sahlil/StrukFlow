"""Google Drive watcher for batch background receipt processing."""

from __future__ import annotations

import argparse
import logging
import os
import time
from typing import Protocol

from core.drive_manager import DriveManager, DriveReceiptFile
from core.gemini_extractor import GeminiReceiptExtractor
from core.schemas import STATUS_AUTO_VERIFIED, ReceiptData, validate_receipt_math
from core.sheets_manager import DuplicateReceiptError, SaveResult, SheetsManager
from core.utils import get_mime_type, load_project_env

logger = logging.getLogger(__name__)


class BytesExtractorProtocol(Protocol):
    def extract_from_bytes(self, data: bytes, mime_type: str) -> ReceiptData: ...


class SheetsProtocol(Protocol):
    def save_receipt(
        self,
        receipt: ReceiptData,
        *,
        status_validasi: str = STATUS_AUTO_VERIFIED,
        allow_duplicate: bool = False,
        timestamp_input: str | None = None,
    ) -> SaveResult: ...


def run_watcher(
    drive_folder_id: str | None = None,
    *,
    once: bool = False,
    skip_existing: bool = False,
    allow_duplicate: bool = False,
    poll_interval: float = 10.0,
) -> None:
    """Poll a Google Drive folder and archive processed receipts back to Drive."""
    if poll_interval <= 0:
        raise ValueError("poll_interval harus lebih besar dari 0.")

    drive_manager = DriveManager(folder_id=drive_folder_id)
    archive_folders = drive_manager.ensure_archive_folders()
    extractor = GeminiReceiptExtractor()
    sheets_manager = SheetsManager()
    sheets_manager.ensure_worksheets(create_dashboard=True)

    initial_files = drive_manager.list_receipt_files()
    seen_ids: set[str] = set()
    if skip_existing:
        seen_ids.update(file.file_id for file in initial_files)
    else:
        ok_count, err_count = process_drive_files(
            initial_files,
            drive_manager=drive_manager,
            archive_folders=archive_folders,
            extractor=extractor,
            sheets_manager=sheets_manager,
            allow_duplicate=allow_duplicate,
        )
        if ok_count or err_count:
            logger.info(
                "Pemrosesan awal Google Drive selesai: %d berhasil, %d gagal.",
                ok_count,
                err_count,
            )

    if once:
        return

    logger.info(
        "Memantau folder Google Drive '%s' setiap %.1f detik...",
        drive_manager.folder_id,
        poll_interval,
    )
    try:
        while True:
            time.sleep(poll_interval)
            new_files = [
                file
                for file in drive_manager.list_receipt_files()
                if file.file_id not in seen_ids
            ]
            for drive_file in new_files:
                seen_ids.add(drive_file.file_id)
            process_drive_files(
                new_files,
                drive_manager=drive_manager,
                archive_folders=archive_folders,
                extractor=extractor,
                sheets_manager=sheets_manager,
                allow_duplicate=allow_duplicate,
            )
    except KeyboardInterrupt:
        logger.info("Menghentikan Google Drive watcher...")


def process_drive_file(
    drive_file: DriveReceiptFile,
    *,
    drive_manager: DriveManager,
    archive_folders: dict[str, str],
    extractor: BytesExtractorProtocol,
    sheets_manager: SheetsProtocol,
    allow_duplicate: bool = False,
) -> bool:
    """Process a Drive receipt without staging it in a local watch folder."""
    try:
        content = drive_manager.download_file(drive_file.file_id)
        receipt = extractor.extract_from_bytes(content, get_mime_type(drive_file.name))
        math_result = validate_receipt_math(receipt)
        if not math_result.is_valid:
            logger.warning(
                "Peringatan matematis pada '%s': %s",
                drive_file.name,
                "; ".join(math_result.warnings),
            )
        result = sheets_manager.save_receipt(
            receipt,
            status_validasi=STATUS_AUTO_VERIFIED,
            allow_duplicate=allow_duplicate,
        )
        drive_manager.move_file(
            drive_file.file_id,
            drive_file.parents,
            archive_folders["processed"],
        )
        logger.info(
            "Berhasil memproses '%s' di Google Drive (ID=%s, Total=%d, Item=%d).",
            drive_file.name,
            result.transaction_id,
            receipt.grand_total,
            result.items_written,
        )
        return True
    except DuplicateReceiptError as exc:
        logger.warning("Duplikat terdeteksi untuk '%s': %s", drive_file.name, exc)
    except Exception as exc:
        logger.exception("Gagal memproses '%s' dari Google Drive: %s", drive_file.name, exc)

    drive_manager.move_file(
        drive_file.file_id,
        drive_file.parents,
        archive_folders["failed"],
    )
    return False


def process_drive_files(
    drive_files: list[DriveReceiptFile],
    *,
    drive_manager: DriveManager,
    archive_folders: dict[str, str],
    extractor: BytesExtractorProtocol,
    sheets_manager: SheetsProtocol,
    allow_duplicate: bool = False,
) -> tuple[int, int]:
    """Process a batch of Drive receipts and return success/failure counts."""
    success_count = 0
    failure_count = 0
    for drive_file in drive_files:
        if process_drive_file(
            drive_file,
            drive_manager=drive_manager,
            archive_folders=archive_folders,
            extractor=extractor,
            sheets_manager=sheets_manager,
            allow_duplicate=allow_duplicate,
        ):
            success_count += 1
        else:
            failure_count += 1
    return success_count, failure_count


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Google Drive watcher untuk pemrosesan struk batch ke Google Sheets",
    )
    parser.add_argument(
        "--drive-folder-id",
        default=os.getenv("DRIVE_FOLDER_ID"),
        help="ID folder Google Drive yang dipantau (default: DRIVE_FOLDER_ID).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Proses semua file yang ada saat ini lalu keluar tanpa memantau terus-menerus.",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Lewati file yang sudah ada di folder saat watcher mulai berjalan.",
    )
    parser.add_argument(
        "--allow-duplicate",
        action="store_true",
        help="Tetap simpan ke Sheets meskipun ID_Transaksi terdeteksi duplikat.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=10.0,
        help="Interval pemeriksaan Google Drive dalam detik (default: 10).",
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
    run_watcher(
        drive_folder_id=args.drive_folder_id,
        once=args.once,
        skip_existing=args.skip_existing,
        allow_duplicate=args.allow_duplicate,
        poll_interval=args.poll_interval,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
