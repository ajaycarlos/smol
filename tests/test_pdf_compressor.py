"""Unit tests for PDFCompressor Ghostscript integration and safety rules."""

from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from smol.core.models import (
    CompressionJob,
    CompressionMode,
    CompressionSettings,
    FileType,
    JobStatus,
    QualityPreference,
)
from smol.core.pdf_compressor import PDFCompressor
from smol.utils.binary_resolver import resolve_ghostscript_binary
from smol.utils.file_ops import TempFileManager


def _create_sample_pdf(path: Path) -> Path:
    rng = random.Random(7)
    img = Image.new("RGB", (1400, 1800), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    for _ in range(300):
        x0 = rng.randint(20, 1200)
        y0 = rng.randint(20, 1600)
        draw.rectangle(
            (x0, y0, x0 + rng.randint(40, 180), y0 + rng.randint(40, 180)),
            fill=(rng.randint(10, 220), rng.randint(10, 220), rng.randint(10, 220)),
        )
    img.save(str(path), "PDF", resolution=300.0)
    return path


class TestPDFCompressor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.temp_mgr = TempFileManager()

    def tearDown(self) -> None:
        self.temp_mgr.cleanup_all()
        self._tmp.cleanup()

    def test_skips_when_pdf_already_smaller_than_target(self) -> None:
        src = self.root / "small.pdf"
        src.write_bytes(b"%PDF-1.4\n%minimal\n%%EOF\n")
        out = self.root / "small_smol.pdf"

        comp = PDFCompressor(gs_binary_path=Path("/nonexistent/gs"), temp_manager=self.temp_mgr)
        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.PDF)
        settings = CompressionSettings(mode=CompressionMode.TARGET_SIZE, target_bytes=100 * 1024)
        res = comp.compress_job(job, settings)
        self.assertEqual(res.status, JobStatus.SKIPPED)
        self.assertTrue(res.skipped_already_smaller)
        self.assertTrue(res.target_met)
        self.assertFalse(out.exists())

    def test_reports_clear_error_when_ghostscript_missing(self) -> None:
        src = _create_sample_pdf(self.root / "doc.pdf")
        out = self.root / "doc_smol.pdf"

        with patch("smol.core.pdf_compressor.resolve_ghostscript_binary", return_value=None):
            comp = PDFCompressor(gs_binary_path=None, temp_manager=self.temp_mgr)
            job = CompressionJob(source_path=src, output_path=out, file_type=FileType.PDF)
            settings = CompressionSettings(mode=CompressionMode.SMALLEST)
            res = comp.compress_job(job, settings)

        self.assertEqual(res.status, JobStatus.ERROR)
        self.assertIn("ghostscript", (res.error_message or "").lower())
        self.assertFalse(out.exists())

    def test_ghostscript_real_pdf_compression_and_target_honesty(self) -> None:
        gs_bin = resolve_ghostscript_binary()
        if gs_bin is None:
            self.skipTest("Ghostscript not installed in test environment")

        src = _create_sample_pdf(self.root / "heavy.pdf")
        orig_size = src.stat().st_size
        out = self.root / "heavy_smol.pdf"
        comp = PDFCompressor(gs_binary_path=gs_bin, temp_manager=self.temp_mgr)

        # Case 1: achievable target via multi-step presets
        achievable_target = max(10 * 1024, orig_size // 2)
        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.PDF)
        res = comp.compress_job(
            job,
            CompressionSettings(
                mode=CompressionMode.TARGET_SIZE,
                target_bytes=achievable_target,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertIn(res.status, (JobStatus.SUCCESS, JobStatus.WARNING))
        self.assertTrue(out.exists())
        self.assertLess(res.compressed_size, orig_size)
        self.assertEqual(res.target_met, res.compressed_size <= achievable_target)
        self.assertEqual(len(self.temp_mgr._paths), 0)

        # Case 2: impossible 1 KB target must NOT claim target was met
        out2 = self.root / "heavy_impossible.pdf"
        job2 = CompressionJob(source_path=src, output_path=out2, file_type=FileType.PDF)
        res2 = comp.compress_job(
            job2,
            CompressionSettings(
                mode=CompressionMode.TARGET_SIZE,
                target_bytes=1000,
                quality_preference=QualityPreference.HIGH_READABILITY,
            ),
        )
        self.assertEqual(res2.status, JobStatus.WARNING)
        self.assertFalse(res2.target_met)
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_ghostscript_smallest_mode_and_strict_target_ceiling(self) -> None:
        gs_bin = resolve_ghostscript_binary()
        if gs_bin is None:
            self.skipTest("Ghostscript not installed in test environment")

        src = _create_sample_pdf(self.root / "heavy_smallest.pdf")
        orig_size = src.stat().st_size
        comp = PDFCompressor(gs_binary_path=gs_bin, temp_manager=self.temp_mgr)

        out_smallest = self.root / "heavy_smallest_out.pdf"
        res_small = comp.compress_job(
            CompressionJob(source_path=src, output_path=out_smallest, file_type=FileType.PDF),
            CompressionSettings(
                mode=CompressionMode.SMALLEST,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertEqual(res_small.status, JobStatus.SUCCESS)
        self.assertTrue(out_smallest.exists())
        self.assertLess(res_small.compressed_size, int(orig_size * 0.6))

        target = 25 * 1024
        out_target = self.root / "heavy_25KB.pdf"
        res_target = comp.compress_job(
            CompressionJob(source_path=src, output_path=out_target, file_type=FileType.PDF),
            CompressionSettings(
                mode=CompressionMode.TARGET_SIZE,
                target_bytes=target,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertEqual(res_target.status, JobStatus.SUCCESS)
        self.assertTrue(res_target.target_met)
        self.assertLessEqual(res_target.compressed_size, target)

    def test_strict_target_ceiling_across_all_sizes_and_repeated_runs(self) -> None:
        gs_bin = resolve_ghostscript_binary()
        if gs_bin is None:
            self.skipTest("Ghostscript not installed in test environment")

        comp = PDFCompressor(gs_binary_path=gs_bin, temp_manager=self.temp_mgr)

        # Multi-page PDF (>1.1 MB) so 1 MB, 500 KB, custom 350 KB, 200 KB are all exercised
        rng = random.Random(27)
        pages = []
        for _ in range(7):
            im = Image.new("RGB", (1500, 1900), (245, 245, 245))
            draw = ImageDraw.Draw(im)
            for _ in range(360):
                x0 = rng.randint(20, 1300)
                y0 = rng.randint(20, 1700)
                draw.rectangle(
                    (x0, y0, x0 + rng.randint(40, 180), y0 + rng.randint(40, 180)),
                    fill=(rng.randint(10, 230), rng.randint(10, 230), rng.randint(10, 230)),
                )
            pages.append(im)
        multi_pdf = self.root / "multi_heavy.pdf"
        pages[0].save(str(multi_pdf), "PDF", resolution=250.0, save_all=True, append_images=pages[1:])
        multi_orig = multi_pdf.stat().st_size
        self.assertGreater(multi_orig, 1024 * 1024)

        # Single-page PDF for 50 KB + custom 75 KB + repeated 100 KB checks
        single_pdf = _create_sample_pdf(self.root / "single_heavy.pdf")

        # Achievable targets on multi-page PDF across standard & custom sizes
        for target in (1000 * 1000, 500 * 1000, 350 * 1000, 200 * 1000):
            runs = 2 if target == 200 * 1000 else 1
            for run_idx in range(runs):
                out = self.root / f"multi_{target}_run{run_idx}.pdf"
                res = comp.compress_job(
                    CompressionJob(source_path=multi_pdf, output_path=out, file_type=FileType.PDF),
                    CompressionSettings(
                        mode=CompressionMode.TARGET_SIZE,
                        target_bytes=target,
                        quality_preference=QualityPreference.BALANCED,
                    ),
                )
                self.assertIn(res.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
                self.assertTrue(res.target_met, f"Target {target} run {run_idx} not met: {res.summary_message}")
                disk_bytes = out.stat().st_size if out.exists() else res.compressed_size
                self.assertLessEqual(disk_bytes, target)
                self.assertLessEqual(disk_bytes, multi_orig)

        for target in (50 * 1000, 75 * 1000, 100 * 1000):
            runs = 2 if target == 100 * 1000 else 1
            for run_idx in range(runs):
                out = self.root / f"single_{target}_run{run_idx}.pdf"
                res = comp.compress_job(
                    CompressionJob(source_path=single_pdf, output_path=out, file_type=FileType.PDF),
                    CompressionSettings(
                        mode=CompressionMode.TARGET_SIZE,
                        target_bytes=target,
                        quality_preference=QualityPreference.BALANCED,
                    ),
                )
                self.assertIn(res.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
                self.assertTrue(res.target_met)
                disk_bytes = out.stat().st_size if out.exists() else res.compressed_size
                self.assertLessEqual(disk_bytes, target)

        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_balanced_fallback_steps_down_to_micro_even_when_above_25pct_margin(self) -> None:
        src = self.root / "heavy_mock.pdf"
        src.write_bytes(b"%PDF-1.4\n" + b"0" * 120000 + b"\n%%EOF\n")
        out = self.root / "heavy_mock_50KB.pdf"
        fake_gs = self.root / "gs"
        fake_gs.write_text("#!/bin/sh\n", encoding="utf-8")

        preset_sizes = {
            "printer": 110000,
            "ebook": 95000,
            "medium": 85000,
            "screen": 75000,
            "compact": 70000,
            "tight": 68000,
            "ultra_compact": 66000,  # > 1.25 * 50,000 (62,500)
            "micro": 48500,          # strictly <= 50,000
        }

        def fake_run(gs_bin, input_path, output_path, preset_name, is_cancelled=None):
            sz = preset_sizes[preset_name]
            output_path.write_bytes(b"%PDF-1.4\n" + b"a" * max(0, sz - 9))
            return True, None

        comp = PDFCompressor(gs_binary_path=fake_gs, temp_manager=self.temp_mgr)
        with patch.object(comp, "_run_ghostscript", side_effect=fake_run):
            res = comp.compress_job(
                CompressionJob(source_path=src, output_path=out, file_type=FileType.PDF),
                CompressionSettings(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=50 * 1000,
                    quality_preference=QualityPreference.BALANCED,
                ),
            )
        self.assertEqual(res.status, JobStatus.SUCCESS)
        self.assertTrue(res.target_met)
        self.assertTrue(out.exists())
        self.assertLessEqual(out.stat().st_size, 50 * 1000)
        self.assertEqual(res.strategy_used, "gs_micro")
        self.assertEqual(len(self.temp_mgr._paths), 0)


if __name__ == "__main__":
    unittest.main()
