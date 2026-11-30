"""Tests for cross-platform single-instance locking, stale PID recovery, and launcher exit."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from smol.app_controller import AppController
from smol.config.store import ConfigStore
from smol.main import main as smol_main
from smol.platform.base import PlatformCapabilities, PlatformHooksBase
from smol.utils.single_instance import SingleInstanceGuard, is_pid_alive


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
    return app  # type: ignore[return-value]


class _DummyHooks(PlatformHooksBase):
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
            global_hooks_supported=False,
            transparency_supported=False,
            status_summary="Headless test mode",
            detail_note="Test hooks",
        )


class TestSingleInstance(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _get_qapp()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.lock_path = self.root / "smol.lock"

    def tearDown(self) -> None:
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def test_acquire_and_release_lock_lifecycle(self) -> None:
        guard = SingleInstanceGuard(lock_path=self.lock_path)
        self.assertTrue(guard.acquire())
        try:
            self.assertTrue(guard.is_acquired)
            self.assertFalse(guard.recovered_stale)
            self.assertTrue(self.lock_path.exists())

            info = guard.read_owner_info()
            self.assertIsNotNone(info)
            self.assertEqual(info["pid"], os.getpid())
            self.assertIsInstance(info.get("port"), int)
            self.assertTrue(info.get("token"))
        finally:
            guard.release()

        self.assertFalse(guard.is_acquired)
        self.assertFalse(self.lock_path.exists())

    def test_stale_pid_lock_recovery_after_crash_or_sigkill(self) -> None:
        # Simulate a stale lock file left behind by a dead process (e.g., SIGKILL).
        dead_pid = 999999
        while is_pid_alive(dead_pid):
            dead_pid += 1

        self.lock_path.write_text(
            json.dumps({"pid": dead_pid, "port": 12345, "token": "stale"}),
            encoding="utf-8",
        )

        guard = SingleInstanceGuard(lock_path=self.lock_path)
        try:
            with self.assertLogs("smol.utils.single_instance", level="WARNING") as logs:
                acquired = guard.acquire()
            self.assertTrue(acquired)
            self.assertTrue(guard.recovered_stale)
            self.assertEqual(guard.stale_pid, dead_pid)
            self.assertTrue(any(str(dead_pid) in msg for msg in logs.output))

            info = guard.read_owner_info()
            self.assertIsNotNone(info)
            self.assertEqual(info["pid"], os.getpid())
        finally:
            guard.release()

    def test_pid_fallback_mode_blocks_live_pid_and_recovers_dead_pid(self) -> None:
        self.lock_path.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        # Force unsupported flock mode and pretend another live PID owns it
        with patch.object(SingleInstanceGuard, "_try_lock_fd", return_value="unsupported"), patch(
            "smol.utils.single_instance.is_pid_alive", return_value=True
        ):
            # Use a different PID in the file so old_pid != os.getpid()
            self.lock_path.write_text(json.dumps({"pid": os.getpid() + 1}), encoding="utf-8")
            guard = SingleInstanceGuard(lock_path=self.lock_path)
            self.assertFalse(guard.acquire(start_server=False))

        dead_pid = 999998
        self.lock_path.write_text(json.dumps({"pid": dead_pid}), encoding="utf-8")
        with patch.object(SingleInstanceGuard, "_try_lock_fd", return_value="unsupported"), patch(
            "smol.utils.single_instance.is_pid_alive", return_value=False
        ):
            guard2 = SingleInstanceGuard(lock_path=self.lock_path)
            try:
                self.assertTrue(guard2.acquire(start_server=False))
                self.assertTrue(guard2.recovered_stale)
                self.assertEqual(guard2.stale_pid, dead_pid)
            finally:
                guard2.release()

    def test_duplicate_launch_signals_existing_instance_and_exits_zero(self) -> None:
        activated = threading.Event()
        primary = SingleInstanceGuard(
            lock_path=self.lock_path,
            on_activate=activated.set,
        )
        self.assertTrue(primary.acquire())
        try:
            secondary = SingleInstanceGuard(lock_path=self.lock_path)
            self.assertFalse(secondary.acquire())
            self.assertTrue(secondary.notify_existing_instance())
            self.assertTrue(activated.wait(timeout=1.5))

            # Verify smol.main.main() exits cleanly with 0 and does not instantiate QApplication.
            activated.clear()
            with patch("smol.main._preflight_environment", return_value=True), patch(
                "PyQt5.QtWidgets.QApplication", side_effect=AssertionError("Should not create QApplication")
            ):
                rc = smol_main(lock_path=str(self.lock_path))
            self.assertEqual(rc, 0)
            self.assertTrue(activated.wait(timeout=1.5))
        finally:
            primary.release()

    def test_cross_process_lock_and_sigkill_recovery(self) -> None:
        env = os.environ.copy()
        repo_src = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = repo_src

        holder_code = (
            "import sys, time; "
            "from pathlib import Path; "
            "from smol.utils.single_instance import SingleInstanceGuard; "
            "g = SingleInstanceGuard(lock_path=Path(sys.argv[1])); "
            "assert g.acquire(); "
            "print('READY', flush=True); "
            "time.sleep(30)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", holder_code, str(self.lock_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            line = proc.stdout.readline().strip() if proc.stdout else ""
            self.assertEqual(line, "READY")

            # While subprocess holds lock, second guard must fail to acquire.
            contender = SingleInstanceGuard(lock_path=self.lock_path)
            self.assertFalse(contender.acquire(start_server=False))

            # Kill holder abruptly (SIGKILL) leaving stale lock file behind.
            proc.kill()
            proc.wait(timeout=5)
            self.assertTrue(self.lock_path.exists())

            # Next launch must recover the stale lock cleanly.
            recovered = SingleInstanceGuard(lock_path=self.lock_path)
            try:
                self.assertTrue(recovered.acquire())
                self.assertTrue(recovered.recovered_stale)
                self.assertEqual(recovered.stale_pid, proc.pid)
            finally:
                recovered.release()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def test_main_runs_preflight_before_acquiring_lock(self) -> None:
        call_order = []

        def fake_preflight() -> bool:
            call_order.append("preflight")
            return True

        def fake_acquire(self_guard, start_server: bool = True) -> bool:
            call_order.append("acquire")
            return False

        with patch("smol.main._preflight_environment", side_effect=fake_preflight), patch.object(
            SingleInstanceGuard, "acquire", fake_acquire
        ), patch.object(SingleInstanceGuard, "notify_existing_instance", return_value=False):
            rc = smol_main(lock_path=str(self.lock_path))

        self.assertEqual(rc, 0)
        self.assertEqual(call_order, ["preflight", "acquire"])

    def test_app_controller_activation_restores_window_and_stop_releases_lock(self) -> None:
        guard = SingleInstanceGuard(lock_path=self.lock_path)
        self.assertTrue(guard.acquire())

        store = ConfigStore(self.root / "cfg.json")
        controller = AppController(
            self.app,
            config_store=store,
            platform_hooks=_DummyHooks(),
            instance_guard=guard,
        )
        controller.start(show_window=False)

        try:
            # Simulate minimized/hidden window being activated by second launch.
            controller.main_window.showMinimized()
            controller.activate_existing_instance()
            self.app.processEvents()
            self.assertTrue(controller.main_window.isVisible())
            self.assertFalse(bool(controller.main_window.windowState() & Qt.WindowMinimized))
        finally:
            # Stopping controller must release lock cleanly.
            controller.stop()

        self.assertFalse(guard.is_acquired)
        self.assertFalse(self.lock_path.exists())
