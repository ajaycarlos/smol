"""Tests for Python environment resolution, import diagnostics, and hook recovery."""

import builtins
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication

from smol.app_controller import AppController
from smol.config.store import ConfigStore
from smol.core.pdf_compressor import PDFCompressor
from smol.main import _preflight_environment
from smol.platform.base import PlatformCapabilities, PlatformHooksBase
from smol.platform.key_listener import KeyHoldListener
from smol.platform.linux_hooks import LinuxHooks
from smol.ui.donut_overlay import DonutState
from smol.utils import env_check


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
    return app  # type: ignore[return-value]


class _FakePynputListener:
    def __init__(self, alive: bool = True, **kwargs) -> None:
        self.kwargs = kwargs
        self._alive = alive
        self._ready = alive
        self.daemon = False
        self.stopped = False

    def start(self) -> None:
        return None

    def is_alive(self) -> bool:
        return self._alive

    def stop(self) -> None:
        self._alive = False
        self.stopped = True


class _FakeKey:
    def __init__(self, name: str) -> None:
        self.name = name


class _DummyX11Hooks(PlatformHooksBase):
    def get_cursor_position(self):
        return (100, 100)

    def is_wayland(self) -> bool:
        return False

    def is_left_mouse_pressed(self) -> bool:
        return False

    def get_capabilities(self) -> PlatformCapabilities:
        return PlatformCapabilities(
            platform_name="Linux (X11)",
            is_wayland=False,
            global_hooks_supported=True,
            transparency_supported=True,
            status_summary="X11 global shortcut & floating donut ready",
            detail_note="Ready for global key + drag.",
        )


def _make_fake_pynput_module(kb_alive: bool = True, mouse_alive: bool = True):
    mod = types.ModuleType("pynput")
    kb_mod = types.ModuleType("pynput.keyboard")
    mouse_mod = types.ModuleType("pynput.mouse")
    kb_mod.Listener = lambda **kw: _FakePynputListener(alive=kb_alive, **kw)  # type: ignore[attr-defined]
    mouse_mod.Listener = lambda **kw: _FakePynputListener(alive=mouse_alive, **kw)  # type: ignore[attr-defined]
    mod.keyboard = kb_mod  # type: ignore[attr-defined]
    mod.mouse = mouse_mod  # type: ignore[attr-defined]
    return mod, kb_mod, mouse_mod


def _block_pynput_import():
    real_import = builtins.__import__

    def _custom_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "pynput" or name.startswith("pynput."):
            raise ModuleNotFoundError("No module named 'pynput'")
        return real_import(name, globals, locals, fromlist, level)

    return _custom_import


class TestEnvAndHookResilience(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _get_qapp()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_key_listener_missing_pynput_diagnostics_and_clean_recovery(self) -> None:
        events = []
        listener = KeyHoldListener(
            target_key="ctrl",
            dwell_ms=40,
            on_hold_start=lambda: events.append("start"),
            on_hold_end=lambda: events.append("end"),
        )

        # 1. Start while pynput is unavailable -> actionable sys.executable & sys.path diagnostics
        with patch("builtins.__import__", side_effect=_block_pynput_import()), patch(
            "smol.utils.env_check.check_module_spec", return_value=False
        ), self.assertLogs("smol.platform.key_listener", level="WARNING") as logs:
            started = listener.start()

        self.assertFalse(started)
        self.assertFalse(listener.is_available)
        self.assertIsNotNone(listener.error_reason)
        err = listener.error_reason or ""
        self.assertIn("pynput", err)
        self.assertIn(sys.executable, err)
        self.assertIn("sys.path=", err)
        self.assertTrue(any(sys.executable in rec for rec in logs.output))

        # 2. Mutate config & touch internal state while in fallback mode
        listener.set_target_key("alt")
        listener.set_dwell_ms(25)
        listener._handle_press(_FakeKey("alt_l"))
        self.assertTrue(listener.is_key_held)

        # 3. Re-initialize once pynput becomes available -> stale state cleared, hooks active
        fake_pynput, fake_kb, fake_mouse = _make_fake_pynput_module()
        with patch.dict(
            sys.modules,
            {
                "pynput": fake_pynput,
                "pynput.keyboard": fake_kb,
                "pynput.mouse": fake_mouse,
            },
        ):
            recovered = listener.start()

        self.assertTrue(recovered)
        self.assertTrue(listener.is_available)
        self.assertIsNone(listener.error_reason)
        self.assertEqual(listener.target_key, "alt")
        self.assertEqual(listener.dwell_ms, 25)
        # Stale pressed state from fallback period must NOT survive start()
        self.assertFalse(listener.is_key_held)
        self.assertFalse(listener.is_holding)
        self.assertEqual(events, [])

        listener.stop()
        self.assertFalse(listener.is_available)

    def test_key_listener_cleans_up_after_failed_thread_startup_and_restarts(self) -> None:
        listener = KeyHoldListener(target_key="ctrl", dwell_ms=30)

        dead_pynput, dead_kb, dead_mouse = _make_fake_pynput_module(kb_alive=False)
        with patch.dict(
            sys.modules,
            {
                "pynput": dead_pynput,
                "pynput.keyboard": dead_kb,
                "pynput.mouse": dead_mouse,
            },
        ):
            self.assertFalse(listener.start())

        self.assertFalse(listener.is_available)
        self.assertIn("stopped during startup", listener.error_reason or "")

        live_pynput, live_kb, live_mouse = _make_fake_pynput_module(kb_alive=True)
        with patch.dict(
            sys.modules,
            {
                "pynput": live_pynput,
                "pynput.keyboard": live_kb,
                "pynput.mouse": live_mouse,
            },
        ):
            self.assertTrue(listener.start())

        self.assertTrue(listener.is_available)
        self.assertIsNone(listener.error_reason)
        listener.stop()

    def test_key_hold_listener_stop_never_hangs_on_blocking_pynput_stop(self) -> None:
        release_event = threading.Event()
        self.addCleanup(release_event.set)

        class _BlockingStopListener:
            def __init__(self, **_kwargs) -> None:
                self._ready = True
                self.daemon = False

            def start(self) -> None:
                return None

            def is_alive(self) -> bool:
                return True

            def stop(self) -> None:
                release_event.wait(timeout=3.0)

        mod = types.ModuleType("pynput")
        kb_mod = types.ModuleType("pynput.keyboard")
        mouse_mod = types.ModuleType("pynput.mouse")
        kb_mod.Listener = _BlockingStopListener  # type: ignore[attr-defined]
        mouse_mod.Listener = _BlockingStopListener  # type: ignore[attr-defined]
        mod.keyboard = kb_mod  # type: ignore[attr-defined]
        mod.mouse = mouse_mod  # type: ignore[attr-defined]

        listener = KeyHoldListener(target_key="ctrl", dwell_ms=200)
        with patch.dict(
            sys.modules,
            {"pynput": mod, "pynput.keyboard": kb_mod, "pynput.mouse": mouse_mod},
        ):
            self.assertTrue(listener.start())

        t0 = time.monotonic()
        listener.stop()
        elapsed = time.monotonic() - t0
        self.assertFalse(listener.is_available)
        self.assertLess(elapsed, 1.5)

    def test_app_controller_fallback_mode_and_reinitialize_recovery(self) -> None:
        store = ConfigStore(self.root / "cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_DummyX11Hooks(),
        )

        # Boot in fallback mode when pynput is missing
        with patch("builtins.__import__", side_effect=_block_pynput_import()), patch(
            "smol.utils.env_check.check_module_spec", return_value=False
        ):
            controller.start(show_window=False)

        self.assertFalse(controller.key_listener.is_available)
        self.assertIn("limited", controller.main_window.status_title.text().lower())
        detail = controller.main_window.status_detail.text()
        self.assertIn("pynput", detail)
        self.assertIn(sys.executable, detail)

        # Manual donut fallback still operates cleanly
        controller.toggle_donut_manual()
        self.assertEqual(controller.donut.state, DonutState.SUMMONED)
        controller.toggle_donut_manual()
        self.assertEqual(controller.donut.state, DonutState.IDLE)

        # Recover hooks via reinitialize_key_listener() without app restart
        fake_pynput, fake_kb, fake_mouse = _make_fake_pynput_module()
        with patch.dict(
            sys.modules,
            {
                "pynput": fake_pynput,
                "pynput.keyboard": fake_kb,
                "pynput.mouse": fake_mouse,
            },
        ):
            ok = controller.reinitialize_key_listener()

        self.assertTrue(ok)
        self.assertTrue(controller.key_listener.is_available)
        self.assertIsNone(controller.key_listener.error_reason)
        self.assertNotIn("limited", controller.main_window.status_title.text().lower())
        self.assertIn("ready", controller.main_window.status_title.text().lower())

        # Stopping ignores any late hold signal
        controller.stop()
        controller._on_hold_started()
        self.assertEqual(controller.donut.state, DonutState.IDLE)
        self.assertFalse(controller.donut.isVisible())

    def test_linux_hooks_missing_xlib_logs_actionable_diagnostics_and_resets(self) -> None:
        hooks = LinuxHooks()
        real_import = builtins.__import__

        def _block_xlib(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "Xlib" or name.startswith("Xlib."):
                raise ModuleNotFoundError("No module named 'Xlib'")
            return real_import(name, globals, locals, fromlist, level)

        with patch.dict(os.environ, {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}, clear=False), patch(
            "builtins.__import__", side_effect=_block_xlib
        ), patch("smol.utils.env_check.check_module_spec", return_value=False), self.assertLogs(
            "smol.platform.linux_hooks", level="WARNING"
        ) as logs:
            self.assertIsNone(hooks.is_key_pressed("ctrl"))

        joined = "\n".join(logs.output)
        self.assertIn(sys.executable, joined)
        self.assertIn("sys.path=", joined)
        self.assertTrue(hooks._x_failed)

        hooks.reset_x11_state()
        self.assertFalse(hooks._x_failed)
        self.assertFalse(hooks._x_error_logged)

    def test_maybe_reexec_into_project_venv_and_loop_guard(self) -> None:
        fake_venv = self.root / "venv"
        if sys.platform == "win32":
            fake_py = fake_venv / "Scripts" / "python.exe"
        else:
            fake_py = fake_venv / "bin" / "python3"
        fake_py.parent.mkdir(parents=True, exist_ok=True)
        fake_py.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_py.chmod(0o755)

        exec_calls = []

        def _fake_execve(path, argv, env):
            exec_calls.append((path, argv, env))

        def _fake_subprocess_call(args, env=None, **kwargs):
            exec_calls.append((args[0], args, env))
            return 0

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("_SMOL_VENV_REEXEC", None)
            os.environ.pop("SMOL_NO_VENV_REEXEC", None)
            with patch(
                "smol.utils.env_check.check_module_spec",
                side_effect=lambda mod: mod != "pynput",
            ), patch(
                "smol.utils.env_check._venv_has_modules",
                return_value=True,
            ), patch(
                "smol.utils.env_check.os.execve", side_effect=_fake_execve
            ), patch(
                "smol.utils.env_check.subprocess.call", side_effect=_fake_subprocess_call
            ), patch(
                "smol.utils.env_check.sys.exit", side_effect=lambda rc: None
            ):
                env_check.maybe_reexec_into_project_venv(["--debug"], repo_root=self.root)

        self.assertEqual(len(exec_calls), 1)
        called_path, called_argv, called_env = exec_calls[0]
        self.assertEqual(called_path, str(fake_py))
        self.assertEqual(called_argv, [str(fake_py), "-m", "smol.main", "--debug"])
        self.assertEqual(called_env["_SMOL_VENV_REEXEC"], "1")
        self.assertIn(str(self.root / "src"), called_env["PYTHONPATH"])

        # Loop guard: must never re-exec when _SMOL_VENV_REEXEC=1
        exec_calls.clear()
        with patch.dict(os.environ, {"_SMOL_VENV_REEXEC": "1"}, clear=False), patch(
            "smol.utils.env_check.check_module_spec", return_value=False
        ), patch(
            "smol.utils.env_check.os.execve", side_effect=_fake_execve
        ), patch(
            "smol.utils.env_check.subprocess.call", side_effect=_fake_subprocess_call
        ), patch(
            "smol.utils.env_check.sys.exit", side_effect=lambda rc: None
        ):
            env_check.maybe_reexec_into_project_venv([], repo_root=self.root)
        self.assertEqual(exec_calls, [])

    def test_preflight_returns_false_cleanly_when_required_deps_missing(self) -> None:
        with patch.dict(os.environ, {"SMOL_NO_VENV_REEXEC": "1"}, clear=False), patch(
            "smol.utils.env_check.check_module_spec",
            side_effect=lambda mod: mod not in ("PyQt5", "PIL"),
        ), self.assertLogs("smol.main", level="ERROR") as logs:
            ok = _preflight_environment()

        self.assertFalse(ok)
        self.assertTrue(any("PyQt5" in line and sys.executable in line for line in logs.output))

    def test_pdf_compressor_handles_ghostscript_oserror_cleanly(self) -> None:
        fake_gs = self.root / "gs"
        fake_gs.write_text("#!/bin/sh\n", encoding="utf-8")
        src = self.root / "sample.pdf"
        src.write_bytes(b"%PDF-1.4\n%%EOF\n")
        out = self.root / "sample_out.pdf"

        comp = PDFCompressor(gs_binary_path=fake_gs)
        with patch("smol.core.pdf_compressor.subprocess.Popen", side_effect=OSError("Permission denied")):
            ok, err = comp._run_ghostscript(fake_gs, src, out, "ebook")

        self.assertFalse(ok)
        self.assertIn("Permission denied", err or "")


if __name__ == "__main__":
    unittest.main()
