"""Unit tests for Ghostscript binary resolution."""

import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from smol.utils.binary_resolver import resolve_ghostscript_binary


class TestBinaryResolver(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_prefers_bundled_binary_over_system_path(self) -> None:
        if os.name == "nt":
            bundled = self.root / "gswin64c.exe"
        else:
            bundled = self.root / "gs"
        bundled.write_text("#!/bin/sh\necho 10.0\n", encoding="utf-8")
        bundled.chmod(bundled.stat().st_mode | stat.S_IEXEC)

        resolved = resolve_ghostscript_binary(extra_search_dirs=[self.root])
        self.assertEqual(resolved, bundled)

    def test_returns_none_when_neither_bundled_nor_path_exists(self) -> None:
        with patch("smol.utils.binary_resolver._get_bundle_roots", return_value=[self.root]), patch(
            "smol.utils.binary_resolver.shutil.which", return_value=None
        ):
            self.assertIsNone(resolve_ghostscript_binary())


if __name__ == "__main__":
    unittest.main()
