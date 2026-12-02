"""Results and recent compression history view.

Displays original vs. compressed size, space saved, percentage reduction,
target achievement status, output path, image/PDF preview thumbnails, and
quick Open Folder / Open File / Compare / Copy actions across Dark and Light themes.
"""

from pathlib import Path
from typing import List, Optional, Set

from PyQt5.QtCore import QEasingCurve, QMimeData, QPropertyAnimation, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from smol.core.models import CompressionJob, FileType, JobStatus
from smol.ui.theme import ThemePalette, get_theme_palette
from smol.utils.file_ops import open_file_default, reveal_in_file_manager
from smol.utils.formatting import format_bytes, format_duration_ms, format_reduction


def _apply_thumbnail_style(
    thumb: QLabel,
    job: CompressionJob,
    palette: ThemePalette,
    size: int = 46,
) -> None:
    """Populate and style a crisp preview badge/thumbnail using active theme tokens."""
    preview_path = job.output_path if (job.output_path and job.output_path.exists()) else job.source_path
    if job.file_type == FileType.IMAGE and preview_path.exists():
        pix = QPixmap(str(preview_path))
        if not pix.isNull():
            scaled = pix.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            thumb.setPixmap(scaled)
            thumb.setText("")
            thumb.setStyleSheet(f"border-radius: 8px; border: 1px solid {palette.border_strong};")
            return

    thumb.setPixmap(QPixmap())
    if job.file_type == FileType.PDF:
        thumb.setText("PDF")
        fg, bg, bd = palette.error, palette.error_bg, palette.error_border
    elif job.file_type == FileType.DOCUMENT:
        thumb.setText((preview_path.suffix.lstrip(".") or "DOC").upper()[:4])
        fg, bg, bd = palette.info, palette.info_bg, palette.info_border
    elif job.file_type == FileType.ARCHIVE:
        thumb.setText("ZIP")
        fg, bg, bd = palette.warning, palette.warning_bg, palette.warning_border
    elif job.file_type == FileType.VIDEO:
        thumb.setText("VID")
        fg, bg, bd = palette.accent, palette.accent_soft, palette.accent_border
    elif job.file_type == FileType.AUDIO:
        thumb.setText("AUD")
        fg, bg, bd = palette.success, palette.success_bg, palette.success_border
    else:
        thumb.setText("FILE")
        fg, bg, bd = palette.text_muted, palette.card_alt_bg, palette.border_strong

    thumb.setStyleSheet(
        f"background-color: {bg}; color: {fg}; font-weight: 700; "
        f"font-size: 11px; border-radius: 8px; border: 1px solid {bd};"
    )


class BeforeAfterDialog(QDialog):
    """Split-screen interactive comparison viewer for original vs compressed image."""

    def __init__(
        self,
        job: CompressionJob,
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.job = job
        self._palette = palette or get_theme_palette()
        self.setWindowTitle(f"SMOL Before & After — {job.source_path.name}")
        self.setMinimumSize(820, 560)
        self._build_ui()
        self.refresh_theme(self._palette)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(self.job.source_path.name)
        title_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        saved_bytes, _, pct = format_reduction(self.job.original_size, self.job.compressed_size)
        self.subtitle_lbl = QLabel(
            f"{format_bytes(self.job.original_size)} → {format_bytes(self.job.compressed_size)} "
            f"({pct} reduction, {format_bytes(max(0, saved_bytes))} saved)"
        )
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.subtitle_lbl)
        header.addLayout(title_col, 1)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        header.addWidget(close_btn)
        layout.addLayout(header)

        split_layout = QHBoxLayout()
        split_layout.setSpacing(14)

        # Left: Original
        orig_card = QFrame()
        orig_card.setObjectName("Card")
        orig_lay = QVBoxLayout(orig_card)
        orig_lay.setContentsMargins(14, 12, 14, 12)
        orig_lay.setSpacing(8)

        orig_hdr = QLabel(f"ORIGINAL ({format_bytes(self.job.original_size)})")
        orig_hdr.setObjectName("SectionHeading")
        orig_lay.addWidget(orig_hdr)

        self.orig_lbl = QLabel()
        self.orig_lbl.setAlignment(Qt.AlignCenter)
        if self.job.source_path.exists():
            pix_orig = QPixmap(str(self.job.source_path))
            if not pix_orig.isNull():
                self.orig_lbl.setPixmap(
                    pix_orig.scaled(380, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                orig_dim = f"{pix_orig.width()} × {pix_orig.height()} px"
            else:
                self.orig_lbl.setText("No Preview")
                orig_dim = "Image"
        else:
            self.orig_lbl.setText("File moved or replaced")
            orig_dim = "Original"

        orig_lay.addWidget(self.orig_lbl, 1)
        orig_meta = QLabel(orig_dim)
        orig_meta.setObjectName("SubtitleLabel")
        orig_meta.setAlignment(Qt.AlignCenter)
        orig_lay.addWidget(orig_meta)
        split_layout.addWidget(orig_card, 1)

        # Right: Compressed
        comp_card = QFrame()
        comp_card.setObjectName("Card")
        comp_lay = QVBoxLayout(comp_card)
        comp_lay.setContentsMargins(14, 12, 14, 12)
        comp_lay.setSpacing(8)

        self.comp_hdr = QLabel(f"COMPRESSED ({format_bytes(self.job.compressed_size)}) — {pct}")
        comp_lay.addWidget(self.comp_hdr)

        self.comp_lbl = QLabel()
        self.comp_lbl.setAlignment(Qt.AlignCenter)
        target_path = (
            self.job.output_path
            if (self.job.output_path and self.job.output_path.exists())
            else self.job.source_path
        )
        if target_path and target_path.exists():
            pix_comp = QPixmap(str(target_path))
            if not pix_comp.isNull():
                self.comp_lbl.setPixmap(
                    pix_comp.scaled(380, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                comp_dim = f"{pix_comp.width()} × {pix_comp.height()} px"
            else:
                self.comp_lbl.setText("No Preview")
                comp_dim = "Image"
        else:
            self.comp_lbl.setText("No Output File")
            comp_dim = "Compressed"

        comp_lay.addWidget(self.comp_lbl, 1)
        comp_meta = QLabel(f"{comp_dim}  •  Strategy: {self.job.strategy_used or 'Optimized'}")
        comp_meta.setObjectName("SubtitleLabel")
        comp_meta.setAlignment(Qt.AlignCenter)
        comp_lay.addWidget(comp_meta)
        split_layout.addWidget(comp_card, 1)

        layout.addLayout(split_layout, 1)

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.subtitle_lbl.setStyleSheet(
            f"color: {palette.info}; font-size: 13px; font-weight: 600;"
        )
        self.comp_hdr.setStyleSheet(
            f"color: {palette.success}; font-weight: 700; font-size: 11px; letter-spacing: 0.7px;"
        )
        preview_box_qss = (
            f"background-color: {palette.card_alt_bg}; "
            f"border: 1px solid {palette.border}; border-radius: 8px; padding: 8px;"
        )
        self.orig_lbl.setStyleSheet(preview_box_qss)
        self.comp_lbl.setStyleSheet(preview_box_qss)


class _ResultRowWidget(QFrame):
    """Displays metrics, preview, status, and actions for a single job."""

    def __init__(
        self,
        job: CompressionJob,
        palette: Optional[ThemePalette] = None,
        animate_entrance: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ResultRow")
        self.job = job
        self._palette = palette or get_theme_palette()
        self._undo_btn: Optional[QPushButton] = None
        self._fade_anim: Optional[QPropertyAnimation] = None

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 11, 14, 11)
        root.setSpacing(12)

        self.thumb_lbl = QLabel()
        self.thumb_lbl.setFixedSize(46, 46)
        self.thumb_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(self.thumb_lbl)

        info = QVBoxLayout()
        info.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.name_lbl = QLabel(job.source_path.name)
        self.name_lbl.setStyleSheet("font-weight: 600; font-size: 13px;")
        title_row.addWidget(self.name_lbl, 1)

        self.badge_lbl = QLabel(self._badge_text(job))
        title_row.addWidget(self.badge_lbl)
        info.addLayout(title_row)

        if job.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED):
            saved_bytes, _, pct_badge = format_reduction(job.original_size, job.compressed_size)
            metrics_text = (
                f"{format_bytes(job.original_size)} → {format_bytes(job.compressed_size)}  •  "
                f"Saved {format_bytes(max(0, saved_bytes))} ({pct_badge})"
            )
            if job.elapsed_ms > 0:
                metrics_text += f"  •  {format_duration_ms(job.elapsed_ms)}"
            metrics_lbl = QLabel(metrics_text)
            metrics_lbl.setStyleSheet("font-size: 12px;")
            info.addWidget(metrics_lbl)

        if job.summary_message:
            msg_lbl = QLabel(job.summary_message)
            msg_lbl.setObjectName("SubtitleLabel")
            msg_lbl.setWordWrap(True)
            info.addWidget(msg_lbl)

        target_for_open = (
            job.output_path
            if (job.output_path is not None and job.output_path.exists())
            else job.source_path
        )
        if job.output_path is not None:
            path_lbl = QLabel(str(job.output_path))
            path_lbl.setObjectName("SubtitleLabel")
            path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            info.addWidget(path_lbl)

        root.addLayout(info, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)

        self.compare_btn: Optional[QPushButton] = None
        self.open_btn: Optional[QPushButton] = None
        self.folder_btn: Optional[QPushButton] = None
        self.copy_btn: Optional[QPushButton] = None

        if job.file_type == FileType.IMAGE and (
            (job.output_path and job.output_path.exists()) or job.source_path.exists()
        ):
            compare_btn = QPushButton("Compare")
            compare_btn.setCursor(Qt.PointingHandCursor)
            compare_btn.clicked.connect(self._open_comparison)
            self.compare_btn = compare_btn
            actions.addWidget(compare_btn)

        if job.output_path is not None and job.output_path.exists():
            open_btn = QPushButton("Open")
            open_btn.setCursor(Qt.PointingHandCursor)
            out_path = job.output_path
            open_btn.clicked.connect(lambda _c=False, p=out_path: open_file_default(p))
            self.open_btn = open_btn
            actions.addWidget(open_btn)

        folder_btn = QPushButton("Folder")
        folder_btn.setCursor(Qt.PointingHandCursor)
        folder_btn.clicked.connect(lambda _c=False, p=target_for_open: reveal_in_file_manager(p))
        folder_btn.setEnabled(target_for_open.exists())
        self.folder_btn = folder_btn
        actions.addWidget(folder_btn)

        if target_for_open.exists():
            copy_btn = QPushButton("Copy")
            copy_btn.setCursor(Qt.PointingHandCursor)
            copy_btn.clicked.connect(lambda _c=False, p=target_for_open, b=copy_btn: self._copy_file(p, b))
            self.copy_btn = copy_btn
            actions.addWidget(copy_btn)

        if job.metadata.get("replaced_original"):
            undo_btn = QPushButton("Undo Replace")
            undo_btn.setCursor(Qt.PointingHandCursor)
            undo_btn.clicked.connect(lambda: self._undo_replace(undo_btn))
            self._undo_btn = undo_btn
            actions.addWidget(undo_btn)

        root.addLayout(actions)
        self.refresh_theme(self._palette)

        if animate_entrance:
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(0.0)
            self.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(180)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.finished.connect(lambda: effect.setEnabled(False))
            self._fade_anim = anim
            anim.start()

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        _apply_thumbnail_style(self.thumb_lbl, self.job, palette, size=46)
        fg, bg, bd = self._badge_tokens(self.job, palette)
        self.badge_lbl.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {bd}; "
            "border-radius: 6px; padding: 2px 7px; font-weight: 700; font-size: 10px;"
        )
        if self._undo_btn is not None:
            self._undo_btn.setStyleSheet(
                f"QPushButton {{ color: {palette.warning}; background-color: {palette.warning_bg}; "
                f"border: 1px solid {palette.warning_border}; border-radius: 7px; padding: 5px 10px; font-weight: 600; }}"
            )

    def _open_comparison(self) -> None:
        dlg = BeforeAfterDialog(self.job, palette=self._palette, parent=self)
        dlg.exec_()

    def _copy_file(self, target_path: Path, button: QPushButton) -> None:
        app = QApplication.instance()
        if app:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(target_path))])
            mime.setText(str(target_path))
            app.clipboard().setMimeData(mime)
            button.setText("Copied!")

    def _undo_replace(self, button: QPushButton) -> None:
        from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER
        restored = GLOBAL_TRASH_UNDO_MANAGER.undo_last()
        if restored:
            button.setText("Restored")
            button.setEnabled(False)

    @staticmethod
    def _badge_text(job: CompressionJob) -> str:
        if job.status == JobStatus.SUCCESS:
            return "TARGET MET" if job.target_bytes else "COMPRESSED"
        if job.status == JobStatus.WARNING:
            return "ABOVE TARGET"
        if job.status == JobStatus.SKIPPED:
            return "ALREADY SMALL" if job.skipped_already_smaller else "KEPT ORIGINAL"
        if job.status == JobStatus.CANCELLED:
            return "CANCELLED"
        return "ERROR"

    @staticmethod
    def _badge_tokens(job: CompressionJob, p: ThemePalette) -> tuple:
        if job.status == JobStatus.SUCCESS:
            return (p.success, p.success_bg, p.success_border)
        if job.status == JobStatus.WARNING:
            return (p.warning, p.warning_bg, p.warning_border)
        if job.status == JobStatus.SKIPPED:
            return (p.info, p.info_bg, p.info_border)
        if job.status == JobStatus.CANCELLED:
            return (p.text_muted, p.card_alt_bg, p.border)
        return (p.error, p.error_bg, p.error_border)


class ResultsView(QWidget):
    """Presents post-compression summary, previews, and folder actions."""

    results_cleared = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._jobs: List[CompressionJob] = []
        self._rows: List[_ResultRowWidget] = []
        self._palette: ThemePalette = get_theme_palette()
        self._keep_history: bool = True
        self._history_limit: int = 100
        self._reduce_animations: bool = False
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.title_label = QLabel("Recent compressions")
        self.title_label.setObjectName("CardTitle")
        header.addWidget(self.title_label)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("SubtitleLabel")
        header.addWidget(self.summary_label, 1)

        self.open_all_btn = QPushButton("Open Folder")
        self.open_all_btn.setObjectName("GhostButton")
        self.open_all_btn.setCursor(Qt.PointingHandCursor)
        self.open_all_btn.setEnabled(False)
        self.open_all_btn.setVisible(False)
        self.open_all_btn.clicked.connect(self._open_output_folders)
        header.addWidget(self.open_all_btn)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("GhostButton")
        self.clear_btn.setCursor(Qt.PointingHandCursor)
        self.clear_btn.setEnabled(False)
        self.clear_btn.clicked.connect(self.clear)
        header.addWidget(self.clear_btn)
        root.addLayout(header)

        self.body_stack = QStackedWidget()

        self.empty_label = QLabel("Your compressed files will show up here.")
        self.empty_label.setObjectName("SubtitleLabel")
        self.empty_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.empty_label.setContentsMargins(2, 4, 2, 4)
        self.body_stack.addWidget(self.empty_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.viewport().setObjectName("ScrollViewport")
        self._container = QWidget()
        self._container.setObjectName("ScrollContent")
        self._list_layout = QVBoxLayout(self._container)
        self._list_layout.setContentsMargins(0, 0, 2, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch()
        self.scroll.setWidget(self._container)
        self.body_stack.addWidget(self.scroll)
        self.body_stack.setCurrentWidget(self.empty_label)

        root.addWidget(self.body_stack, 1)

    def set_reduce_animations(self, reduced: bool) -> None:
        self._reduce_animations = bool(reduced)

    def set_history_policy(self, keep_history: bool, limit: int = 100) -> None:
        self._keep_history = bool(keep_history)
        self._history_limit = max(10, min(500, int(limit)))
        if not self._keep_history and self._jobs:
            self.clear()
        else:
            self._trim_to_limit()

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        for row in self._rows:
            row.refresh_theme(palette)

    @property
    def item_count(self) -> int:
        return len(self._jobs)

    def _trim_to_limit(self) -> None:
        while len(self._jobs) > self._history_limit:
            self._jobs.pop()
            row = self._rows.pop()
            self._list_layout.removeWidget(row)
            row.deleteLater()
        self._refresh_summary()

    def add_results(self, jobs: List[CompressionJob]) -> None:
        """Prepend newest compression results to the recent compressions list."""
        if not self._keep_history:
            return
        animate = (not self._reduce_animations) and self.isVisible()
        for job in reversed(jobs):
            self._jobs.insert(0, job)
            row = _ResultRowWidget(job, palette=self._palette, animate_entrance=animate)
            self._rows.insert(0, row)
            self._list_layout.insertWidget(0, row)
        self._trim_to_limit()

    def _refresh_summary(self) -> None:
        if not self._jobs:
            self.summary_label.setText("")
            self.open_all_btn.setEnabled(False)
            self.open_all_btn.setVisible(False)
            self.clear_btn.setEnabled(False)
            self.body_stack.setCurrentWidget(self.empty_label)
            return

        total_orig = sum(
            j.original_size for j in self._jobs
            if j.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED)
        )
        total_final = sum(
            j.compressed_size for j in self._jobs
            if j.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED)
        )
        saved = max(0, total_orig - total_final)
        _, _, badge = format_reduction(total_orig, total_final)
        outputs_exist = any(j.output_path and j.output_path.exists() for j in self._jobs)

        self.summary_label.setText(
            f"{len(self._jobs)} item{'s' if len(self._jobs) != 1 else ''}  •  "
            f"Saved {format_bytes(saved)} ({badge})"
        )
        self.open_all_btn.setVisible(outputs_exist)
        self.open_all_btn.setEnabled(outputs_exist)
        self.clear_btn.setEnabled(True)
        self.body_stack.setCurrentWidget(self.scroll)

    def _open_output_folders(self) -> None:
        opened_dirs: Set[Path] = set()
        for job in self._jobs:
            if job.output_path and job.output_path.exists():
                parent = job.output_path.parent.resolve()
                if parent not in opened_dirs:
                    opened_dirs.add(parent)
                    reveal_in_file_manager(job.output_path)

    def clear(self) -> None:
        for row in self._rows:
            self._list_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        self._jobs.clear()
        self._refresh_summary()
        self.results_cleared.emit()
