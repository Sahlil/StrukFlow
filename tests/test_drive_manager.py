"""Unit tests for Google Drive intake and archiving."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from core.drive_manager import DriveConfigError, DriveManager


class FakeDriveHttpError(Exception):
    def __init__(self, status: int) -> None:
        self.resp = SimpleNamespace(status=status)


class TestDriveManager(unittest.TestCase):
    def test_lists_only_supported_files_and_preserves_parent_ids(self) -> None:
        service = Mock()
        service.files.return_value.list.return_value.execute.return_value = {
            "files": [
                {"id": "receipt-1", "name": "receipt.jpg", "parents": ["intake"]},
                {"id": "notes", "name": "notes.txt", "parents": ["intake"]},
                {
                    "id": "archive",
                    "name": "processed",
                    "parents": ["intake"],
                    "mimeType": "application/vnd.google-apps.folder",
                },
            ]
        }

        files = DriveManager(folder_id="intake", service=service).list_receipt_files()

        self.assertEqual(
            [(file.file_id, file.name, file.parents) for file in files],
            [("receipt-1", "receipt.jpg", ("intake",))],
        )

    def test_move_file_removes_original_parent_and_adds_archive_parent(self) -> None:
        service = Mock()

        DriveManager(folder_id="intake", service=service).move_file(
            "receipt-1",
            ("intake",),
            "processed",
        )

        service.files.return_value.update.assert_called_once_with(
            fileId="receipt-1",
            addParents="processed",
            removeParents="intake",
            fields="id,parents",
            supportsAllDrives=True,
        )

    def test_missing_folder_access_returns_actionable_configuration_error(self) -> None:
        service = Mock()
        service.files.return_value.get.return_value.execute.side_effect = FakeDriveHttpError(404)

        with self.assertRaisesRegex(DriveConfigError, "DRIVE_FOLDER_ID"):
            DriveManager(folder_id="intake", service=service).ensure_archive_folders()
