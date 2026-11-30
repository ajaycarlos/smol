"""Tests for Smart Compression & Workflow features: watched folders, clipboard, and comparison."""

import os
from pathlib import Path
import tempfile
import time
import unittest

from PyQt5.QtGui import QColor, QImage
from PyQt5.QtWidgets import QApplication

from smol.config.defaults import MB_BYTES, PLATFORM_QUICK_LIMITS
from smol.core.models import CompressionJob, DropTargetOverride, FileType, JobStatus
from smol.ui.results_view import BeforeAfterDialog, ResultsView, _ResultRowWidget
from smol.utils.folder_watcher import DropzoneFolderWatcher
from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER

os.environ["QT_QPA_PLATFORM"] = "offscreen"


class TestSmartWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_platform_quick_limits_structure(self) -> None:
        limits = {item[0]: item[2] for item in PLATFORM_QUICK_LIMITS}
        self.assertIn("discord", limits)
        self.assertIn("whatsapp", limits)
        self.assertIn("email", limits)
        self.assertEqual(limits["discord"], 25 * MB_BYTES)
        self.assertEqual(limits["whatsapp"], 16 * MB_BYTES)

    def test_dropzone_folder_watcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            watch_path = Path(tmpdir).resolve()
            detected = []

            def _on_detected(files):
                detected.extend(files)

            watcher = DropzoneFolderWatcher(on_files_detected=_on_detected)
            started = watcher.start_watching(watch_path)
            self.assertTrue(started)
            self.assertTrue(watcher.is_active)
            self.assertEqual(watcher.watched_directory, watch_path)

            # Creating a supported image file should be detected
            test_img = watch_path / "drop_sample.png"
            test_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
            watcher._on_directory_changed(str(watch_path))
            watcher._process_pending_files()

            self.assertEqual(len(detected), 1)
            self.assertEqual(detected[0].name, "drop_sample.png")

            watcher.stop_watching()
            self.assertFalse(watcher.is_active)

    def test_before_after_dialog_and_results_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmppath = Path(tmpdir)
            src = tmppath / "photo.png"
            out = tmppath / "photo_smol.png"

            # Create dummy images
            img = QImage(100, 100, QImage.Format_RGB32)
            img.fill(QColor("blue"))
            img.save(str(src), "PNG")

            img_out = QImage(100, 100, QImage.Format_RGB32)
            img_out.fill(QColor("green"))
            img_out.save(str(out), "PNG")

            job = CompressionJob(
                source_path=src,
                output_path=out,
                file_type=FileType.IMAGE,
                original_size=src.stat().st_size,
                compressed_size=out.stat().st_size,
                status=JobStatus.SUCCESS,
                metadata={"replaced_original": True},
            )

            row = _ResultRowWidget(job)
            self.assertIsNotNone(row)

            # Test BeforeAfterDialog instantiation
            dlg = BeforeAfterDialog(job)
            self.assertIn("photo.png", dlg.windowTitle())

    def test_clipboard_image_copy_and_restore(self) -> None:
        clipboard = self.app.clipboard()
        test_img = QImage(32, 32, QImage.Format_RGB32)
        test_img.fill(QColor("red"))
        clipboard.setImage(test_img)
        self.assertFalse(clipboard.image().isNull())


if __name__ == "__main__":
    unittest.main()
