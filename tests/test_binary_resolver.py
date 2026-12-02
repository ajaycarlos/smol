"""Unit tests for Ghostscript binary resolution."""

import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from smol.utils.binary_resolver import (
    get_clean_subprocess_env,
    get_ghostscript_info,
    resolve_ghostscript_binary,
)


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

    def test_get_clean_subprocess_env_strips_pyinstaller_internal_paths_on_posix(self) -> None:
        if os.name == "nt":
            return
        fake_meipass = "/opt/smol/_internal"
        with patch("smol.utils.binary_resolver.sys") as mock_sys, patch.dict(
            os.environ,
            {
                "LD_LIBRARY_PATH": f"{fake_meipass}:/usr/local/lib",
                "LD_LIBRARY_PATH_ORIG": "/usr/local/lib",
                "QT_PLUGIN_PATH": f"{fake_meipass}/PyQt5/Qt5/plugins",
            },
            clear=False,
        ):
            mock_sys.platform = "linux"
            mock_sys.frozen = True
            mock_sys._MEIPASS = fake_meipass
            mock_sys.executable = "/opt/smol/smol"
            cleaned = get_clean_subprocess_env(Path("/usr/bin/gs"))
            self.assertEqual(cleaned.get("LD_LIBRARY_PATH"), "/usr/local/lib")
            self.assertNotIn("QT_PLUGIN_PATH", cleaned)

    def test_get_ghostscript_info_rejects_broken_binary_and_falls_back(self) -> None:
        if os.name == "nt":
            return
        bad_gs = self.root / "bad_gs"
        bad_gs.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        bad_gs.chmod(bad_gs.stat().st_mode | stat.S_IEXEC)
        good_gs = self.root / "good_gs"
        good_gs.write_text("#!/bin/sh\necho 10.02.1\n", encoding="utf-8")
        good_gs.chmod(good_gs.stat().st_mode | stat.S_IEXEC)

        self.assertEqual(get_ghostscript_info(bad_gs), (None, None))
        with patch(
            "smol.utils.binary_resolver._iter_ghostscript_candidates",
            return_value=[bad_gs, good_gs],
        ):
            resolved, ver = get_ghostscript_info()
            self.assertEqual(resolved, good_gs)
            self.assertEqual(ver, "10.02.1")


if __name__ == "__main__":
    unittest.main()
