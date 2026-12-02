"""Unit tests for file operations, temp file cleanup, and formatting utilities."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from smol.utils.file_ops import (
    TempFileManager,
    atomic_commit_file,
    format_size_suffix,
    generate_output_path,
    open_file_default,
    reveal_in_file_manager,
)
from smol.utils.formatting import format_bytes, format_duration_ms, format_reduction


class TestFileOpsAndFormatting(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_generate_output_path_avoids_overwrite_and_collisions(self) -> None:
        src = self.root / "report.pdf"
        src.write_bytes(b"%PDF-1.4\n")

        first = generate_output_path(src, suffix="_smol")
        self.assertEqual(first, self.root / "report_smol.pdf")
        first.write_bytes(b"existing")

        second = generate_output_path(src, suffix="_smol")
        self.assertEqual(second, self.root / "report_smol_1.pdf")

        # Even if caller passes empty suffix, never returns source_path
        safe = generate_output_path(src, suffix="")
        self.assertNotEqual(safe.resolve(), src.resolve())

    def test_size_suffixed_output_naming_examples_and_collisions(self) -> None:
        self.assertEqual(format_size_suffix("target_size", 50 * 1000), "_50KB")
        self.assertEqual(format_size_suffix("target_size", 100 * 1000), "_100KB")
        self.assertEqual(format_size_suffix("target_size", 200 * 1000), "_200KB")
        self.assertEqual(format_size_suffix("target_size", 500 * 1000), "_500KB")
        self.assertEqual(format_size_suffix("target_size", 1000 * 1000), "_1MB")
        self.assertEqual(format_size_suffix("smallest", None), "_smallest")

        cases = [
            ("photo.jpg", "_50KB", "photo_50KB.jpg"),
            ("report.pdf", "_100KB", "report_100KB.pdf"),
            ("image.png", "_200KB", "image_200KB.png"),
            ("scan.pdf", "_500KB", "scan_500KB.pdf"),
            ("deck.pdf", "_1MB", "deck_1MB.pdf"),
            ("photo.jpg", "_smallest", "photo_smallest.jpg"),
        ]
        for fname, size_sfx, expected in cases:
            src = self.root / fname
            if not src.exists():
                src.write_bytes(b"original")
            out = generate_output_path(src, size_suffix=size_sfx)
            self.assertEqual(out.name, expected)
            self.assertNotEqual(out.resolve(), src.resolve())

        # Collision handling preserves original and appends _1, _2
        photo = self.root / "photo.jpg"
        first = generate_output_path(photo, size_suffix="_50KB")
        first.write_bytes(b"first")
        second = generate_output_path(photo, size_suffix="_50KB")
        self.assertEqual(second.name, "photo_50KB_1.jpg")

    def test_temp_file_manager_tracks_and_cleans(self) -> None:
        mgr = TempFileManager()
        t1 = mgr.create_temp_file(suffix=".jpg", directory=self.root)
        t2 = mgr.create_temp_file(suffix=".pdf", directory=self.root)
        self.assertTrue(t1.exists())
        self.assertTrue(t2.exists())

        mgr.remove(t1)
        self.assertFalse(t1.exists())
        self.assertTrue(t2.exists())

        mgr.cleanup_all()
        self.assertFalse(t2.exists())

    def test_atomic_commit_file(self) -> None:
        mgr = TempFileManager()
        tmp = mgr.create_temp_file(suffix=".txt", directory=self.root)
        tmp.write_text("final-data", encoding="utf-8")
        dest = self.root / "sub" / "out.txt"
        atomic_commit_file(tmp, dest)
        self.assertTrue(dest.exists())
        self.assertEqual(dest.read_text(encoding="utf-8"), "final-data")
        self.assertFalse(tmp.exists())

    def test_formatting_helpers(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1000), "1.0 KB")
        self.assertEqual(format_bytes(50300), "50.3 KB")
        self.assertEqual(format_bytes(1000 * 1000), "1.0 MB")

        saved, pct, badge = format_reduction(1000, 250)
        self.assertEqual(saved, 750)
        self.assertAlmostEqual(pct, 75.0)
        self.assertEqual(badge, "-75.0%")

        self.assertEqual(format_duration_ms(450), "450 ms")
        self.assertEqual(format_duration_ms(1250), "1.25 s")

    def test_open_and_reveal_use_clean_env_on_linux(self) -> None:
        sample = self.root / "sample.png"
        sample.write_bytes(b"\x89PNG\r\n\x1a\n")
        if os.name != "nt":
            with patch("smol.utils.file_ops.sys.platform", "linux"), patch(
                "smol.utils.file_ops.shutil.which",
                side_effect=lambda name: f"/usr/bin/{name}" if name == "xdg-open" else None,
            ), patch("smol.utils.file_ops.subprocess.Popen") as mock_popen, patch(
                "smol.utils.file_ops.get_clean_subprocess_env",
                return_value={"PATH": "/usr/bin"},
            ):
                self.assertTrue(open_file_default(sample))
                mock_popen.assert_called_once()
                self.assertEqual(mock_popen.call_args[0][0], ["xdg-open", str(sample.resolve())])
                self.assertEqual(mock_popen.call_args[1]["env"], {"PATH": "/usr/bin"})

                mock_popen.reset_mock()
                self.assertTrue(reveal_in_file_manager(sample))
                mock_popen.assert_called_once()
                self.assertEqual(mock_popen.call_args[0][0], ["xdg-open", str(self.root.resolve())])
                self.assertEqual(mock_popen.call_args[1]["env"], {"PATH": "/usr/bin"})


if __name__ == "__main__":
    unittest.main()
