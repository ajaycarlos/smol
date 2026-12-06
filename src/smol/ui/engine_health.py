"""Actionable Engine Health quick-fix pills and installation helper dialog.

Provides live status pills for Ghostscript, FFmpeg, and Pillow with one-click
installation commands tailored to the host operating system and themed cleanly
for both Dark and Light modes.
"""

import platform
import shutil
import sys
from typing import List, Optional, Sequence, Tuple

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

from smol.ui.theme import ThemePalette, get_theme_palette
from smol.utils.binary_resolver import get_ffmpeg_info, get_ghostscript_info


def get_recommended_install_command(
    missing_engines: Optional[Sequence[str]] = None,
) -> Tuple[str, str]:
    """Return (platform_name, terminal_install_command) for missing engines."""
    requested = {str(item).strip().lower() for item in (missing_engines or ())}
    need_gs = (not requested) or any("ghostscript" in item or "pdf" in item for item in requested)
    need_ff = (not requested) or any("ffmpeg" in item or "media" in item or "audio" in item or "video" in item for item in requested)
    if not need_gs and not need_ff:
        need_gs = True
        need_ff = True

    system = platform.system().lower()
    if system == "linux":
        apt_pkgs = " ".join(p for p, need in (("ghostscript", need_gs), ("ffmpeg", need_ff)) if need)
        dnf_pkgs = " ".join(p for p, need in (("ghostscript", need_gs), ("ffmpeg-free", need_ff)) if need)
        pac_pkgs = apt_pkgs
        if shutil.which("apt") or shutil.which("apt-get"):
            return "Ubuntu / Linux Mint / Debian", f"sudo apt update && sudo apt install -y {apt_pkgs}"
        if shutil.which("dnf"):
            return "Fedora / RHEL", f"sudo dnf install -y {dnf_pkgs}"
        if shutil.which("pacman"):
            return "Arch Linux / Manjaro", f"sudo pacman -S --noconfirm {pac_pkgs}"
        return "Linux (Generic)", f"sudo apt install {apt_pkgs}"
    if system == "windows":
        is_legacy_win = False
        get_win_ver = getattr(sys, "getwindowsversion", None)
        if callable(get_win_ver):
            try:
                is_legacy_win = get_win_ver().major < 10
            except Exception:
                is_legacy_win = False
        if not is_legacy_win and platform.release().strip() in ("7", "8", "8.1", "Vista", "XP"):
            is_legacy_win = True

        if is_legacy_win:
            tools = " and ".join(
                label
                for label, need in (
                    ("Ghostscript (32-bit gswin32c.exe or 64-bit gswin64c.exe)", need_gs),
                    ("FFmpeg (ffmpeg.exe / ffprobe.exe)", need_ff),
                )
                if need
            )
            return (
                "Windows 7 / 8.1",
                f"Download & install {tools}, then add its bin folder to PATH (or place binaries in binaries\\windows\\).",
            )

        win_pkgs = " ".join(
            p for p, need in (("Ghostscript.Ghostscript", need_gs), ("Gyan.FFmpeg", need_ff)) if need
        )
        return "Windows 10 / 11", f"winget install {win_pkgs}"
    if system == "darwin":
        mac_pkgs = " ".join(p for p, need in (("ghostscript", need_gs), ("ffmpeg", need_ff)) if need)
        return "macOS", f"brew install {mac_pkgs}"
    return "Generic", "Install ghostscript and ffmpeg from your system package manager."


class EngineQuickFixDialog(QDialog):
    """Themed modal presenting one-click installation commands for missing engines."""

    def __init__(
        self,
        engine_name: str,
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
        missing_engines: Optional[Sequence[str]] = None,
    ) -> None:
        super().__init__(parent)
        self.engine_name = engine_name
        self._missing_engines = list(missing_engines) if missing_engines else [engine_name]
        self._palette = palette or get_theme_palette()
        self.setWindowTitle(f"Install {engine_name} for SMOL")
        self.setMinimumWidth(500)
        self._build_ui()
        self.refresh_theme(self._palette)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        plat_name, cmd = get_recommended_install_command(self._missing_engines)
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

        self.cmd_card = QFrame()
        self.cmd_card.setObjectName("SubCard")
        cmd_lay = QHBoxLayout(self.cmd_card)
        cmd_lay.setContentsMargins(12, 10, 12, 10)

        self.cmd_lbl = QLabel(cmd)
        self.cmd_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.cmd_lbl.setWordWrap(True)
        cmd_lay.addWidget(self.cmd_lbl, 1)

        copy_btn = QPushButton("Copy")
        copy_btn.clicked.connect(self._copy_command)
        cmd_lay.addWidget(copy_btn)
        layout.addWidget(self.cmd_card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.cmd_card.setStyleSheet(
            f"background-color: {palette.input_bg}; "
            f"border: 1px solid {palette.border_strong}; border-radius: 8px;"
        )
        self.cmd_lbl.setStyleSheet(
            f"font-family: monospace; font-size: 12px; color: {palette.info};"
        )

    def _copy_command(self) -> None:
        app = QApplication.instance()
        if app:
            app.clipboard().setText(self._cmd)
            sender = self.sender()
            if isinstance(sender, QPushButton):
                sender.setText("Copied!")


class EngineHealthWidget(QWidget):
    """Row of live, actionable engine health status pills."""

    engines_rechecked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette: ThemePalette = get_theme_palette()
        self._gs_missing: bool = False
        self._ff_missing: bool = False
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.img_pill = QLabel("Images: Ready")
        layout.addWidget(self.img_pill)

        self.doc_pill = QLabel("Docs & ZIP: Ready")
        layout.addWidget(self.doc_pill)

        self.gs_btn = QPushButton("PDF (Ghostscript): Checking…")
        self.gs_btn.setCursor(Qt.PointingHandCursor)
        self.gs_btn.clicked.connect(self._on_gs_clicked)
        layout.addWidget(self.gs_btn)

        self.ff_btn = QPushButton("Media (FFmpeg): Checking…")
        self.ff_btn.setCursor(Qt.PointingHandCursor)
        self.ff_btn.clicked.connect(self._on_ff_clicked)
        layout.addWidget(self.ff_btn)

        layout.addStretch()

    def _pill_qss(self, fg: str, bg: str, bd: str, bold: bool = False) -> str:
        weight = "700" if bold else "600"
        return (
            f"background-color: {bg}; color: {fg}; "
            f"border: 1px solid {bd}; border-radius: 12px; "
            f"padding: 4px 10px; font-weight: {weight}; font-size: 11px;"
        )

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._apply_pill_styles()

    def _apply_pill_styles(self) -> None:
        p = self._palette
        self.img_pill.setStyleSheet(self._pill_qss(p.success, p.success_bg, p.success_border))
        self.doc_pill.setStyleSheet(self._pill_qss(p.info, p.info_bg, p.info_border))

        if self._gs_missing:
            self.gs_btn.setStyleSheet(
                f"QPushButton {{ {self._pill_qss(p.warning, p.warning_bg, p.warning_border, bold=True)} }}"
                f"QPushButton:hover {{ border-color: {p.warning}; }}"
            )
        else:
            self.gs_btn.setStyleSheet(
                f"QPushButton {{ {self._pill_qss(p.success, p.success_bg, p.success_border)} }}"
            )

        if self._ff_missing:
            self.ff_btn.setStyleSheet(
                f"QPushButton {{ {self._pill_qss(p.warning, p.warning_bg, p.warning_border, bold=True)} }}"
                f"QPushButton:hover {{ border-color: {p.warning}; }}"
            )
        else:
            self.ff_btn.setStyleSheet(
                f"QPushButton {{ {self._pill_qss(p.success, p.success_bg, p.success_border)} }}"
            )

    def missing_engines(self) -> List[str]:
        missing: List[str] = []
        if self._gs_missing:
            missing.append("Ghostscript")
        if self._ff_missing:
            missing.append("FFmpeg")
        return missing

    def refresh(self) -> Tuple[bool, bool]:
        gs_path, _gs_ver = get_ghostscript_info()
        ff_path, _ff_ver = get_ffmpeg_info()

        if gs_path:
            self.gs_btn.setText("PDF (Ghostscript): Ready")
            self._gs_missing = False
        else:
            self.gs_btn.setText("PDF (Ghostscript): Install")
            self._gs_missing = True

        if ff_path:
            self.ff_btn.setText("Media (FFmpeg): Ready")
            self._ff_missing = False
        else:
            self.ff_btn.setText("Media (FFmpeg): Install")
            self._ff_missing = True

        self._apply_pill_styles()
        return (not self._gs_missing, not self._ff_missing)

    def _on_gs_clicked(self) -> None:
        if self._gs_missing:
            dlg = EngineQuickFixDialog("Ghostscript", palette=self._palette, parent=self)
            dlg.exec_()
            self.refresh()
            self.engines_rechecked.emit()

    def _on_ff_clicked(self) -> None:
        if self._ff_missing:
            dlg = EngineQuickFixDialog("FFmpeg", palette=self._palette, parent=self)
            dlg.exec_()
            self.refresh()
            self.engines_rechecked.emit()
