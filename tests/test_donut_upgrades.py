"""Tests for signature donut micro-interaction upgrades and radial quick actions."""

import os
from pathlib import Path
import tempfile
import unittest

from PyQt5.QtCore import QMimeData, QPoint, Qt, QUrl
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from PyQt5.QtWidgets import QApplication

from smol.config.defaults import KB_BYTES, MB_BYTES
from smol.core.models import CompressionJob, CompressionMode, DropTargetOverride, FileType, JobStatus
from smol.ui.donut_overlay import (
    DEFAULT_IMAGE_RADIAL_SEGMENTS,
    DEFAULT_MEDIA_RADIAL_SEGMENTS,
    DonutOverlay,
    DonutState,
)
from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER, TrashUndoManager

os.environ["QT_QPA_PLATFORM"] = "offscreen"


class TestDonutUpgrades(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_contextual_petal_presets_switching(self) -> None:
        donut = DonutOverlay()
        self.assertEqual(len(donut.segments), len(DEFAULT_IMAGE_RADIAL_SEGMENTS))
        self.assertEqual(donut.segments[0].key, "50KB")

        # Switch to media category (audio/video)
        donut.set_file_category("media")
        self.assertEqual(len(donut.segments), len(DEFAULT_MEDIA_RADIAL_SEGMENTS))
        self.assertEqual(donut.segments[0].key, "5MB")
        self.assertEqual(donut.segments[2].key, "16MB")  # WhatsApp preset
        self.assertEqual(donut.segments[3].key, "25MB")  # Discord preset

        # Switch back to image/default
        donut.set_file_category("image")
        self.assertEqual(donut.segments[0].key, "50KB")
        self.assertEqual(donut.segments[4].key, "1MB")

    def test_enable_sounds_toggle_safe_headless(self) -> None:
        donut = DonutOverlay()
        donut.set_enable_sounds(True)
        # Playing sound should never crash or raise in headless mode
        donut._play_snap_sound()

        donut.set_enable_sounds(False)
        donut._play_snap_sound()
        self.assertFalse(donut._enable_sounds)

    def test_reduction_labels_and_hover_calc(self) -> None:
        donut = DonutOverlay()
        donut._hover_file_size = 500 * KB_BYTES  # 500 KB incoming file
        donut._hovered_segment_index = 0  # 50 KB segment (90% reduction)
        donut._refresh_hover_labels()
        self.assertIn("50 KB", donut._status_title)
        self.assertIn("-90%", donut._status_subtitle)

        # Petal target larger than incoming file (e.g. 1 MB petal for 500 KB file)
        donut._hovered_segment_index = 4  # 1 MB
        donut._refresh_hover_labels()
        self.assertIn("already smaller", donut._status_subtitle)

    def test_modifier_actions_subtitle(self) -> None:
        donut = DonutOverlay()
        donut._modifier_action = "clipboard"
        donut._refresh_hover_labels()
        self.assertIn("Clipboard", donut._status_subtitle)

        donut._modifier_action = "replace"
        donut._refresh_hover_labels()
        self.assertIn("Replace", donut._status_subtitle)

    def test_safe_trash_and_undo_manager(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmppath = Path(tmpdir)
            source = tmppath / "document.pdf"
            source.write_text("sample content", encoding="utf-8")

            manager = TrashUndoManager(fallback_dir=tmppath / "trash_backup")
            trashed_path, info_path = manager.safe_trash_file(source)

            self.assertIsNotNone(trashed_path)
            self.assertTrue(trashed_path.exists())
            self.assertFalse(source.exists())

            # Record and undo
            manager.record_replacement(source, trashed_path, info_path)
            self.assertTrue(manager.can_undo)

            # Create replacement file
            source.write_text("compressed content", encoding="utf-8")

            # Restore original
            restored = manager.undo_last()
            self.assertIsNotNone(restored)
            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "sample content")
            self.assertFalse(manager.can_undo)

    def test_embedded_donut_overlay_mode(self) -> None:
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QWidget

        host = QWidget()
        host.resize(600, 420)
        host.show()
        self.addCleanup(host.close)
        donut = DonutOverlay(size_scale=0.84, embedded=True, parent=host)
        self.assertEqual(donut.windowFlags() & Qt.WindowType_Mask, Qt.Widget)
        self.assertTrue(donut.testAttribute(Qt.WA_TransparentForMouseEvents))

        donut.summon_embedded(220.0, 140.0, 600.0, 420.0, file_size=4_200_000, category="image")
        self.assertEqual(donut.state, DonutState.HOVER_READY)
        self.assertTrue(donut.isVisible())
        self.assertIsNotNone(donut._simulated_rooms)

        donut._set_overlay_opacity(0.6)
        self.assertAlmostEqual(donut._get_overlay_opacity(), 0.6, places=2)

        donut.set_compressing(55, "200 KB")
        self.assertEqual(donut.state, DonutState.COMPRESSING)

        donut.show_outcome(DonutState.SUCCESS, "", "", auto_hide_ms=0)
        self.assertEqual(donut.state, DonutState.SUCCESS)
        self.assertEqual(donut._status_title, "")

        donut.hide_overlay()
        self.assertEqual(donut.state, DonutState.IDLE)
        self.assertFalse(donut.isVisible())


if __name__ == "__main__":
    unittest.main()
