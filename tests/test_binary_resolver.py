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

    def test_windows_32bit_prefers_gswin32c_and_checks_x86_subdir_and_program_files(self) -> None:
        from smol.utils.binary_resolver import _iter_ghostscript_candidates

        x86_dir = self.root / "binaries" / "windows" / "x86"
        generic_dir = self.root / "binaries" / "windows"
        x86_dir.mkdir(parents=True)
        generic_dir.mkdir(parents=True, exist_ok=True)
        gs32_bundled = x86_dir / "gswin32c.exe"
        gs64_generic = generic_dir / "gswin64c.exe"
        gs32_bundled.write_bytes(b"MZ")
        gs64_generic.write_bytes(b"MZ")

        prog_x86_gs = self.root / "ProgramFiles" / "gs" / "gs10.03.0" / "bin" / "gswin32c.exe"
        prog_x86_gs.parent.mkdir(parents=True)
        prog_x86_gs.write_bytes(b"MZ")

        with patch("smol.utils.binary_resolver.sys") as mock_sys, patch(
            "smol.utils.binary_resolver._get_bundle_roots", return_value=[self.root]
        ), patch(
            "smol.utils.binary_resolver.shutil.which", return_value=None
        ), patch.dict(
            os.environ,
            {
                "PROCESSOR_ARCHITECTURE": "x86",
                "PROCESSOR_ARCHITEW6432": "",
                "ProgramFiles": str(self.root / "ProgramFiles"),
                "ProgramFiles(x86)": str(self.root / "ProgramFiles"),
                "ProgramW6432": "",
            },
            clear=False,
        ):
            mock_sys.platform = "win32"
            mock_sys.maxsize = 2**31 - 1
            candidates = _iter_ghostscript_candidates()

        self.assertEqual(candidates[0], gs32_bundled)
        self.assertIn(prog_x86_gs, candidates)
        # Native 32-bit Windows OS must not pick 64-bit gswin64c.exe
        self.assertNotIn(gs64_generic, candidates)

    def test_engine_health_install_command_distinguishes_win7_and_win10(self) -> None:
        from smol.ui.engine_health import get_recommended_install_command

        with patch("smol.ui.engine_health.platform.system", return_value="Windows"), patch(
            "smol.ui.engine_health.platform.release", return_value="7"
        ), patch("smol.ui.engine_health.sys") as mock_sys:
            mock_sys.getwindowsversion.return_value = type("WinVer", (), {"major": 6, "minor": 1})()
            plat_label, cmd = get_recommended_install_command(["Ghostscript", "FFmpeg"])
        self.assertIn("Windows 7", plat_label)
        self.assertNotIn("winget", cmd)
        self.assertIn("gswin32c.exe", cmd)

        with patch("smol.ui.engine_health.platform.system", return_value="Windows"), patch(
            "smol.ui.engine_health.platform.release", return_value="10"
        ), patch("smol.ui.engine_health.sys") as mock_sys:
            mock_sys.getwindowsversion.return_value = type("WinVer", (), {"major": 10, "minor": 0})()
            plat_label10, cmd10 = get_recommended_install_command(["Ghostscript"])
        self.assertEqual(plat_label10, "Windows 10 / 11")
        self.assertIn("winget install", cmd10)


if __name__ == "__main__":
    unittest.main()
