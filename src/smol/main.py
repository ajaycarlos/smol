"""Application entry point for SMOL.

Configures platform DPI awareness, initializes the Qt application event loop,
instantiates AppController, and cleans up resources on exit.
"""

import logging
import signal
import sys
from typing import Optional

from smol.utils.env_check import (
    diagnose_runtime_environment,
    format_search_paths,
    maybe_reexec_into_project_venv,
)
from smol.utils.single_instance import SingleInstanceGuard

logger = logging.getLogger(__name__)


def _preflight_environment() -> bool:
    """Verify runtime environment and log actionable diagnostics before UI startup."""
    maybe_reexec_into_project_venv(sys.argv[1:], logger_obj=logger)

    report = diagnose_runtime_environment()
    if report.missing_required:
        missing_str = ", ".join(report.missing_required)
        venv_hint = (
            f"Run with '{report.project_venv_python} -m smol.main' or './run_smol.sh'."
            if report.project_venv_python is not None
            else f"Install dependencies with: {report.executable} -m pip install -r requirements.txt"
        )
        logger.error(
            "Missing required Python dependencies (%s) in interpreter %r "
            "(VIRTUAL_ENV=%r, sys.path=%s). %s",
            missing_str,
            report.executable,
            report.virtual_env or "none",
            format_search_paths(report.sys_path),
            venv_hint,
        )
        return False

    if report.missing_optional:
        logger.warning(
            "Optional global-hook dependencies missing (%s) in interpreter %r "
            "(VIRTUAL_ENV=%r, sys.path=%s). SMOL will run with manual/in-app drop fallback. "
            "Install into this environment with: %s -m pip install -r requirements.txt",
            ", ".join(report.missing_optional),
            report.executable,
            report.virtual_env or "none",
            format_search_paths(report.sys_path),
            report.executable,
        )

    if report.ghostscript_path is not None:
        logger.info(
            "Ghostscript detected at %s (version=%s).",
            report.ghostscript_path,
            report.ghostscript_version or "unknown",
        )
    else:
        logger.warning(
            "Ghostscript binary not found on bundled binaries/ or PATH. "
            "Image compression works normally, but PDF compression requires Ghostscript."
        )

    return True


def _install_signal_handlers(app, controller) -> object:
    """Install clean shutdown handlers for SIGINT, SIGTERM, and SIGHUP."""
    from PyQt5.QtCore import QTimer

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %s; shutting down SMOL cleanly.", signum)
        QTimer.singleShot(0, controller.quit_application)

    for sig_name in ("SIGINT", "SIGTERM", "SIGHUP"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except (OSError, ValueError):
                pass

    # Periodic no-op timer lets Python process pending OS signals during Qt's exec_().
    pump = QTimer(app)
    pump.setInterval(250)
    pump.timeout.connect(lambda: None)
    pump.start()
    return pump


def main(lock_path: Optional[str] = None) -> int:
    """Bootstrap and start the SMOL desktop application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if not _preflight_environment():
        return 1

    from pathlib import Path

    guard = SingleInstanceGuard(
        lock_path=Path(lock_path) if lock_path is not None else None
    )
    if not guard.acquire():
        owner = guard.read_owner_info()
        owner_pid = owner.get("pid") if owner else "unknown"
        if guard.notify_existing_instance():
            logger.info(
                "SMOL is already running (PID %s); brought existing window to front.",
                owner_pid,
            )
        else:
            logger.info(
                "SMOL is already running (PID %s); exiting duplicate launcher.",
                owner_pid,
            )
        return 0

    try:
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        from smol.app_controller import AppController
        from smol.platform import create_platform_hooks

        platform_hooks = create_platform_hooks()
        platform_hooks.configure_dpi_awareness()

        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

        app = QApplication(sys.argv)
        app.setApplicationName("SMOL")
        app.setOrganizationName("SMOL")
        app.setQuitOnLastWindowClosed(True)

        controller = AppController(
            app,
            platform_hooks=platform_hooks,
            instance_guard=guard,
        )
        _signal_pump = _install_signal_handlers(app, controller)
        controller.start(show_window=True)
        return app.exec_()
    finally:
        guard.release()


if __name__ == "__main__":
    sys.exit(main())
