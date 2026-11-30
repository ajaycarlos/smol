"""Actionable Engine Health quick-fix pills and installation helper dialog.

Provides live status pills for Ghostscript, FFmpeg, and Pillow with one-click
installation commands tailored to the host operating system.
"""

import platform
import shutil
import sys
from typing import Optional, Tuple

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from smol.utils.binary_resolver import get_ffmpeg_info, get_ghostscript_info


def get_recommended_install_command() -> Tuple[str, str]:
    """Return (platform_name, terminal_install_command) for missing engines."""
    system = platform.system().lower()
    if system == "linux":
        # Check distribution
        if shutil.which("apt") or shutil.which("apt-get"):
            return "Ubuntu / Linux Mint / Debian", "sudo apt update && sudo apt install -y ghostscript ffmpeg"
        if shutil.which("dnf"):
            return "Fedora / RHEL", "sudo dnf install -y ghostscript ffmpeg-free"
        if shutil.which("pacman"):
            return "Arch Linux / Manjaro", "sudo pacman -S --noconfirm ghostscript ffmpeg"
        return "Linux (Generic)", "sudo apt install ghostscript ffmpeg"
    elif system == "windows":
        return "Windows 10 / 11", "winget install Ghostscript.Ghostscript Gyan.FFmpeg"
    elif system == "darwin":
        return "macOS", "brew install ghostscript ffmpeg"
    return "Generic", "Install ghostscript and ffmpeg from your system package manager."


class EngineQuickFixDialog(QDialog):
    """Themed modal presenting one-click installation commands for missing engines."""

    def __init__(self, engine_name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.engine_name = engine_name
        self.setWindowTitle(f"Install {engine_name} for SMOL")
        self.setMinimumWidth(500)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        plat_name, cmd = get_recommended_install_command()
        self._cmd = cmd

        hdr = QLabel(f"Install {self.engine_name} ({plat_name})")
        hdr.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(hdr)

        desc = QLabel(
            f"SMOL processes all files locally on your computer with zero cloud uploads. "
            f"To enable compression for {self.engine_name}, run this command in your terminal:"
        )
        desc.setObjectName("SubtitleLabel")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        cmd_card = QFrame()
        cmd_card.setObjectName("Card")
        cmd_card.setStyleSheet("background-color: #12141c; border-radius: 6px; padding: 10px;")
        cmd_lay = QHBoxLayout(cmd_card)
        cmd_lay.setContentsMargins(10, 8, 10, 8)

        self.cmd_lbl = QLabel(cmd)
        self.cmd_lbl.setStyleSheet("font-family: monospace; font-size: 12px; color: #38bdf8;")
        self.cmd_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cmd_lay.addWidget(self.cmd_lbl, 1)

        copy_btn = QPushButton("Copy 📋")
        copy_btn.clicked.connect(self._copy_command)
        cmd_lay.addWidget(copy_btn)
        layout.addWidget(cmd_card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def _copy_command(self) -> None:
        app = QApplication.instance()
        if app:
            app.clipboard().setText(self._cmd)
            self.sender().setText("Copied! ✓")


class EngineHealthWidget(QWidget):
    """Row of live, actionable engine health status pills."""

    engines_rechecked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # 1. Images (Pillow) - always ready
        self.img_pill = QLabel("Images: Ready ✓")
        self.img_pill.setStyleSheet(
            "background-color: rgba(16, 185, 129, 0.15); color: #34d399; "
            "border: 1px solid rgba(16, 185, 129, 0.4); border-radius: 12px; "
            "padding: 4px 10px; font-weight: 600; font-size: 11px;"
        )
        layout.addWidget(self.img_pill)

        # 2. Documents & ZIP - always ready
        self.doc_pill = QLabel("Docs & ZIP: Ready ✓")
        self.doc_pill.setStyleSheet(
            "background-color: rgba(56, 189, 248, 0.15); color: #38bdf8; "
            "border: 1px solid rgba(56, 189, 248, 0.4); border-radius: 12px; "
            "padding: 4px 10px; font-weight: 600; font-size: 11px;"
        )
        layout.addWidget(self.doc_pill)

        # 3. PDF (Ghostscript)
        self.gs_btn = QPushButton("PDF (Ghostscript): Checking…")
        self.gs_btn.setCursor(Qt.PointingHandCursor)
        self.gs_btn.clicked.connect(self._on_gs_clicked)
        layout.addWidget(self.gs_btn)

        # 4. Audio & Video (FFmpeg)
        self.ff_btn = QPushButton("Media (FFmpeg): Checking…")
        self.ff_btn.setCursor(Qt.PointingHandCursor)
        self.ff_btn.clicked.connect(self._on_ff_clicked)
        layout.addWidget(self.ff_btn)

        layout.addStretch()

    def refresh(self) -> None:
        gs_path, gs_ver = get_ghostscript_info()
        ff_path, ff_ver = get_ffmpeg_info()

        if gs_path:
            self.gs_btn.setText(f"PDF (Ghostscript): Ready ✓")
            self.gs_btn.setStyleSheet(
                "QPushButton { background-color: rgba(16, 185, 129, 0.15); color: #34d399; "
                "border: 1px solid rgba(16, 185, 129, 0.4); border-radius: 12px; "
                "padding: 4px 10px; font-weight: 600; font-size: 11px; }"
                "QPushButton:hover { background-color: rgba(16, 185, 129, 0.25); }"
            )
            self._gs_missing = False
        else:
            self.gs_btn.setText("PDF (Ghostscript): Missing ⚠ Quick Fix")
            self.gs_btn.setStyleSheet(
                "QPushButton { background-color: rgba(245, 158, 11, 0.18); color: #fbbf24; "
                "border: 1px solid rgba(245, 158, 11, 0.5); border-radius: 12px; "
                "padding: 4px 10px; font-weight: 700; font-size: 11px; }"
                "QPushButton:hover { background-color: rgba(245, 158, 11, 0.30); }"
            )
            self._gs_missing = True

        if ff_path:
            self.ff_btn.setText(f"Media (FFmpeg): Ready ✓")
            self.ff_btn.setStyleSheet(
                "QPushButton { background-color: rgba(16, 185, 129, 0.15); color: #34d399; "
                "border: 1px solid rgba(16, 185, 129, 0.4); border-radius: 12px; "
                "padding: 4px 10px; font-weight: 600; font-size: 11px; }"
                "QPushButton:hover { background-color: rgba(16, 185, 129, 0.25); }"
            )
            self._ff_missing = False
        else:
            self.ff_btn.setText("Media (FFmpeg): Missing ⚠ Quick Fix")
            self.ff_btn.setStyleSheet(
                "QPushButton { background-color: rgba(245, 158, 11, 0.18); color: #fbbf24; "
                "border: 1px solid rgba(245, 158, 11, 0.5); border-radius: 12px; "
                "padding: 4px 10px; font-weight: 700; font-size: 11px; }"
                "QPushButton:hover { background-color: rgba(245, 158, 11, 0.30); }"
            )
            self._ff_missing = True

    def _on_gs_clicked(self) -> None:
        if getattr(self, "_gs_missing", False):
            dlg = EngineQuickFixDialog("Ghostscript", parent=self)
            dlg.exec_()
            self.refresh()
            self.engines_rechecked.emit()

    def _on_ff_clicked(self) -> None:
        if getattr(self, "_ff_missing", False):
            dlg = EngineQuickFixDialog("FFmpeg", parent=self)
            dlg.exec_()
            self.refresh()
            self.engines_rechecked.emit()
