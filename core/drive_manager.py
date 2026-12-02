"""Google Drive client for receipt intake and archiving."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.utils import load_project_env

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"


class DriveConfigError(RuntimeError):
    """Raised when Google Drive configuration is missing or invalid."""


@dataclass(frozen=True)
class DriveReceiptFile:
    """A receipt file listed directly inside the configured Drive intake folder."""

    file_id: str
    name: str
    parents: tuple[str, ...]


class DriveManager:
    """Lists, downloads, and archives receipt files using the Drive API."""

    def __init__(
        self,
        folder_id: str | None = None,
        service_account_file: str | Path | None = None,
        *,
        service: Any | None = None,
    ) -> None:
        load_project_env()
        self.folder_id = (
            folder_id if folder_id is not None else os.getenv("DRIVE_FOLDER_ID", "")
        ).strip()
        sa_env = (
            os.getenv("SERVICE_ACCOUNT_FILE")
            or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
            or "service-account-key.json"
        )
        self.service_account_file = Path(
            service_account_file if service_account_file is not None else sa_env
        )
        self._service = service

    def _get_service(self) -> Any:
        if self._service is not None:
            return self._service
        if not self.folder_id:
            raise DriveConfigError(
                "DRIVE_FOLDER_ID belum dikonfigurasi. "
                "Tambahkan ID folder Google Drive di file .env atau environment variable."
            )
        if not self.service_account_file.is_file():
            raise DriveConfigError(
                f"File kredensial Service Account tidak ditemukan: {self.service_account_file}."
            )

        try:
            from google.oauth2.service_account import Credentials
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise ImportError(
                "Pustaka 'google-api-python-client' belum terpasang. "
                "Jalankan: pip install -r requirements.txt"
            ) from exc

        credentials = Credentials.from_service_account_file(
            str(self.service_account_file),
            scopes=[DRIVE_SCOPE],
        )
        self._service = build("drive", "v3", credentials=credentials, cache_discovery=False)
        return self._service

    def _list(self, query: str, *, fields: str) -> list[dict[str, Any]]:
        service = self._get_service()
        results: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            response = (
                service.files()
                .list(
                    q=query,
                    pageSize=1000,
                    pageToken=page_token,
                    fields=f"nextPageToken, files({fields})",
                    includeItemsFromAllDrives=True,
                    supportsAllDrives=True,
                )
                .execute(num_retries=3)
            )
            results.extend(response.get("files", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                return results

    def _ensure_intake_folder_access(self) -> None:
        """Validate that the configured intake folder exists and accepts child files."""
        try:
            folder = (
                self._get_service()
                .files()
                .get(
                    fileId=self.folder_id,
                    fields="id,mimeType,capabilities(canAddChildren)",
                    supportsAllDrives=True,
                )
                .execute(num_retries=3)
            )
        except Exception as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status in {403, 404}:
                raise DriveConfigError(
                    "Folder Google Drive tidak ditemukan atau tidak dapat diakses oleh "
                    "Service Account. Periksa DRIVE_FOLDER_ID dan bagikan folder tersebut "
                    "ke email Service Account dengan izin Editor."
                ) from exc
            raise

        if folder.get("mimeType") != FOLDER_MIME_TYPE:
            raise DriveConfigError("DRIVE_FOLDER_ID harus menunjuk ke sebuah folder Google Drive.")
        if folder.get("capabilities", {}).get("canAddChildren") is False:
            raise DriveConfigError(
                "Service Account tidak dapat menambahkan file ke folder Google Drive. "
                "Berikan izin Editor pada folder tersebut."
            )

    def ensure_archive_folders(self) -> dict[str, str]:
        """Find or create processed/failed folders inside the intake folder."""
        if not self.folder_id:
            raise DriveConfigError("DRIVE_FOLDER_ID belum dikonfigurasi.")
        service = self._get_service()
        self._ensure_intake_folder_access()
        archive_ids: dict[str, str] = {}
        for folder_name in ("processed", "failed"):
            escaped_name = folder_name.replace("\\", "\\\\").replace("'", "\\'")
            query = (
                f"'{self.folder_id}' in parents and name = '{escaped_name}' "
                f"and mimeType = '{FOLDER_MIME_TYPE}' and trashed = false"
            )
            matches = self._list(query, fields="id,name")
            if matches:
                archive_ids[folder_name] = matches[0]["id"]
                continue
            created = (
                service.files()
                .create(
                    body={
                        "name": folder_name,
                        "mimeType": FOLDER_MIME_TYPE,
                        "parents": [self.folder_id],
                    },
                    fields="id",
                    supportsAllDrives=True,
                )
                .execute(num_retries=3)
            )
            archive_ids[folder_name] = created["id"]
        return archive_ids

    def list_receipt_files(self) -> list[DriveReceiptFile]:
        """List supported, non-folder files directly in the intake folder."""
        if not self.folder_id:
            raise DriveConfigError("DRIVE_FOLDER_ID belum dikonfigurasi.")
        query = (
            f"'{self.folder_id}' in parents and trashed = false "
            f"and mimeType != '{FOLDER_MIME_TYPE}'"
        )
        files = self._list(query, fields="id,name,parents,mimeType")
        from core.utils import is_supported_receipt_file

        return [
            DriveReceiptFile(
                file_id=item["id"],
                name=item["name"],
                parents=tuple(item.get("parents", [])),
            )
            for item in files
            if is_supported_receipt_file(item.get("name", ""))
        ]

    def download_file(self, file_id: str) -> bytes:
        """Download a Drive file into memory."""
        try:
            from googleapiclient.http import MediaIoBaseDownload
        except ImportError as exc:
            raise ImportError(
                "Pustaka 'google-api-python-client' belum terpasang. "
                "Jalankan: pip install -r requirements.txt"
            ) from exc

        request = self._get_service().files().get_media(
            fileId=file_id,
            supportsAllDrives=True,
        )
        buffer = io.BytesIO()
        downloader = MediaIoBaseDownload(buffer, request)
        done = False
        while not done:
            _, done = downloader.next_chunk(num_retries=3)
        return buffer.getvalue()

    def move_file(
        self,
        file_id: str,
        current_parents: tuple[str, ...],
        destination_folder_id: str,
    ) -> None:
        """Move a receipt from its current parent into an archive folder."""
        self._get_service().files().update(
            fileId=file_id,
            addParents=destination_folder_id,
            removeParents=",".join(current_parents),
            fields="id,parents",
            supportsAllDrives=True,
        ).execute(num_retries=3)
