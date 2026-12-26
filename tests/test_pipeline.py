"""Unit tests for CompressionPipeline batch routing and error isolation."""

from copy import deepcopy
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from smol.config.defaults import DEFAULT_CONFIG
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    DropTargetOverride,
    FileType,
    JobStatus,
)
from smol.core.pipeline import CompressionPipeline
from smol.utils.binary_resolver import resolve_ghostscript_binary
from smol.utils.file_ops import TempFileManager, format_size_suffix


class TestCompressionPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.temp_mgr = TempFileManager()
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["image"]["mode"] = "smallest"
        self.pipeline = CompressionPipeline(config=self.cfg, temp_manager=self.temp_mgr)

    def tearDown(self) -> None:
        self.temp_mgr.cleanup_all()
        self._tmp.cleanup()

    def test_batch_isolates_invalid_files_from_valid_ones(self) -> None:
        valid_img = self.root / "photo.jpg"
        rng = random.Random(11)
        im = Image.new("RGB", (800, 600))
        draw = ImageDraw.Draw(im)
        for _ in range(200):
            x0, y0 = rng.randint(0, 700), rng.randint(0, 500)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 90, 160))
        im.save(str(valid_img), "JPEG", quality=96)

        bad_txt = self.root / "readme.txt"
        bad_txt.write_text("not an image", encoding="utf-8")

        missing = self.root / "ghost.png"

        jobs = [
            CompressionJob(source_path=valid_img),
            CompressionJob(source_path=bad_txt),
            CompressionJob(source_path=missing),
        ]

        finished_events = []
        self.pipeline.process_jobs(
            jobs,
            max_workers=2,
            on_job_finished=lambda idx, job: finished_events.append((idx, job.status)),
        )

        self.assertEqual(len(finished_events), 3)
        self.assertEqual(jobs[0].file_type, FileType.IMAGE)
        self.assertIn(jobs[0].status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
        self.assertTrue((self.root / "photo_smallest.jpg").exists())

        self.assertEqual(jobs[1].status, JobStatus.ERROR)
        self.assertIn("unsupported format", (jobs[1].error_message or "").lower())

        self.assertEqual(jobs[2].status, JobStatus.ERROR)
        self.assertIn("not found", (jobs[2].error_message or "").lower())
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_per_drop_target_override_produces_size_suffixed_file_without_mutating_defaults(self) -> None:
        src = self.root / "banner.jpg"
        rng = random.Random(99)
        im = Image.new("RGB", (1000, 700))
        draw = ImageDraw.Draw(im)
        for _ in range(300):
            x0, y0 = rng.randint(0, 900), rng.randint(0, 600)
            draw.rectangle((x0, y0, x0 + 90, y0 + 90), fill=(rng.randint(0, 255), 130, 80))
        im.save(str(src), "JPEG", quality=97)
        orig_bytes = src.read_bytes()

        override = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=50 * 1000,
            label="50 KB",
            size_suffix="_50KB",
        )
        job = CompressionJob(source_path=src, target_override=override)
        result = self.pipeline.process_single(job)

        self.assertEqual(result.status, JobStatus.SUCCESS)
        self.assertTrue(result.target_met)
        self.assertIsNotNone(result.output_path)
        self.assertEqual(result.output_path.name, "banner_50KB.jpg")  # type: ignore[union-attr]
        self.assertTrue(result.output_path.exists())  # type: ignore[union-attr]
        self.assertLessEqual(result.compressed_size, 50 * 1000)
        # Original untouched & default config untouched
        self.assertEqual(src.read_bytes(), orig_bytes)
        self.assertEqual(self.cfg["image"]["mode"], "smallest")

    def test_universal_strict_ceiling_across_all_sizes_and_repeated_runs(self) -> None:
        rng = random.Random(77)
        im = Image.new("RGB", (2200, 1500))
        draw = ImageDraw.Draw(im)
        for y in range(0, 1500, 12):
            for x in range(0, 2200, 12):
                draw.rectangle(
                    (x, y, x + 11, y + 11),
                    fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)),
                )
        img_src = self.root / "poster.jpg"
        im.save(str(img_src), "JPEG", quality=98)
        img_orig_bytes = img_src.read_bytes()

        targets = [
            50 * 1000,
            100 * 1000,
            200 * 1000,
            500 * 1000,
            1000 * 1000,
            150 * 1000,  # custom
        ]
        for target in targets:
            suffix = format_size_suffix("target_size", target)
            # Run via DropTargetOverride twice (repeated runs)
            for run_idx in range(2):
                override = DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=target,
                    label=suffix.lstrip("_"),
                    size_suffix=suffix,
                )
                res = self.pipeline.process_single(
                    CompressionJob(source_path=img_src, target_override=override)
                )
                self.assertIn(res.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
                self.assertTrue(res.target_met, f"Failed for target={target} run={run_idx}: {res.summary_message}")
                if res.output_path is not None:
                    self.assertTrue(res.output_path.exists())
                    self.assertEqual(res.compressed_size, res.output_path.stat().st_size)
                self.assertLessEqual(res.compressed_size, target)
                self.assertLessEqual(res.compressed_size, len(img_orig_bytes))

        # Config-driven target (without DropTargetOverride) for 100 KB
        cfg_100 = deepcopy(DEFAULT_CONFIG)
        cfg_100["image"]["mode"] = "target_size"
        cfg_100["image"]["preset"] = "100 KB"
        cfg_100["image"].pop("target_bytes", None)
        pipe_cfg = CompressionPipeline(config=cfg_100, temp_manager=self.temp_mgr)
        res_cfg = pipe_cfg.process_single(CompressionJob(source_path=img_src))
        self.assertEqual(res_cfg.status, JobStatus.SUCCESS)
        self.assertTrue(res_cfg.target_met)
        self.assertLessEqual(res_cfg.output_path.stat().st_size, 100 * 1000)  # type: ignore[union-attr]

        # PDF pipeline strict ceiling check when Ghostscript is available
        if resolve_ghostscript_binary() is not None:
            pdf_src = self.root / "doc.pdf"
            im.save(str(pdf_src), "PDF", resolution=250.0)
            for target in (50 * 1000, 100 * 1000, 200 * 1000, 150 * 1000):
                override = DropTargetOverride(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=target,
                    label=f"{target // 1000} KB",
                    size_suffix=f"_{target // 1000}KB",
                )
                res_pdf = self.pipeline.process_single(
                    CompressionJob(source_path=pdf_src, target_override=override)
                )
                self.assertIn(res_pdf.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))
                self.assertTrue(res_pdf.target_met)
                actual = res_pdf.output_path.stat().st_size if res_pdf.output_path else res_pdf.compressed_size
                self.assertLessEqual(actual, target)

        self.assertEqual(img_src.read_bytes(), img_orig_bytes)

    def test_pipeline_post_conditions_reject_over_target_and_drop_bloated_output(self) -> None:
        src = self.root / "tiny.jpg"
        Image.new("RGB", (200, 200), (40, 80, 120)).save(str(src), "JPEG", quality=85)
        orig_size = src.stat().st_size

        def fake_over_target(job, settings, progress_cb=None, is_cancelled=None):
            job.output_path.write_bytes(b"\xff\xd8" + b"x" * max(10, orig_size - 100))
            job.status = JobStatus.SUCCESS
            job.target_met = True  # Intentionally lie to test pipeline enforcement
            return job

        override_tight = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=1024,
            label="1 KB",
            size_suffix="_1KB",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_over_target):
            res1 = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override_tight))
        self.assertEqual(res1.status, JobStatus.ERROR)
        self.assertFalse(res1.target_met)
        self.assertIsNone(res1.output_path)
        self.assertFalse((self.root / "tiny_1KB.jpg").exists())
        self.assertIn("target size exceeded", (res1.error_message or "").lower())
        self.assertIn(f"{1024:,} B", res1.error_message or "")

        def fake_bloated(job, settings, progress_cb=None, is_cancelled=None):
            job.output_path.write_bytes(b"\xff\xd8" + b"y" * (orig_size + 500))
            job.status = JobStatus.SUCCESS
            return job

        override_bloated = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=1024,
            label="1 KB",
            size_suffix="_1KB_bloated",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_bloated):
            res2 = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override_bloated))
        self.assertEqual(res2.status, JobStatus.ERROR)
        self.assertFalse(res2.target_met)
        self.assertIsNone(res2.output_path)
        self.assertTrue(res2.kept_smaller_original)
        self.assertFalse((self.root / "tiny_1KB_bloated.jpg").exists())
        self.assertIn(f"{orig_size:,} B", res2.error_message or "")

    def test_oversized_output_is_rejected_without_writing_file_and_reports_actual_vs_target(self) -> None:
        src = self.root / "heavy_scan.jpg"
        rng = random.Random(55)
        im = Image.new("RGB", (1400, 1000))
        draw = ImageDraw.Draw(im)
        for _ in range(300):
            x0, y0 = rng.randint(0, 1300), rng.randint(0, 900)
            draw.rectangle((x0, y0, x0 + 80, y0 + 80), fill=(rng.randint(0, 255), 100, 180))
        im.save(str(src), "JPEG", quality=98)
        orig_size = src.stat().st_size
        self.assertGreater(orig_size, 150 * 1000)

        def fake_oversized_143kb(job, settings, progress_cb=None, is_cancelled=None):
            job.output_path.write_bytes(b"\xff\xd8" + b"x" * 143_200)
            job.compressed_size = 143_202
            job.status = JobStatus.SUCCESS
            job.target_met = True
            return job

        override_50kb = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=50 * 1000,
            label="50 KB",
            size_suffix="_50KB",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_oversized_143kb):
            res = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override_50kb))

        self.assertEqual(res.status, JobStatus.ERROR)
        self.assertFalse(res.target_met)
        self.assertIsNone(res.output_path)
        self.assertFalse((self.root / "heavy_scan_50KB.jpg").exists())
        self.assertEqual(res.metadata.get("attempted_size"), 143_202)
        self.assertIn("143,202 B", res.error_message or "")
        self.assertIn("50,000 B", res.error_message or "")

    def test_post_encode_fallback_recovers_oversized_first_pass(self) -> None:
        src = self.root / "recover.jpg"
        Image.new("RGB", (400, 300), (40, 80, 120)).save(str(src), "JPEG", quality=95)
        orig_size = src.stat().st_size
        calls = []

        def fake_two_pass(job, settings, progress_cb=None, is_cancelled=None):
            calls.append(settings.quality_preference.value)
            if len(calls) == 1:
                job.output_path.write_bytes(b"\xff\xd8" + b"a" * max(10, orig_size - 50))
                job.compressed_size = job.output_path.stat().st_size
                job.status = JobStatus.WARNING
                job.target_met = False
            else:
                job.output_path.write_bytes(b"\xff\xd8" + b"b" * 100)
                job.compressed_size = 102
                job.status = JobStatus.SUCCESS
                job.target_met = True
            return job

        override = DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=500,
            label="500 B",
            size_suffix="_500B",
        )
        with patch.object(self.pipeline.image_compressor, "compress_job", side_effect=fake_two_pass):
            res = self.pipeline.process_single(CompressionJob(source_path=src, target_override=override))

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1], "max_compact")
        self.assertEqual(res.status, JobStatus.SUCCESS)
        self.assertTrue(res.target_met)
        self.assertIsNotNone(res.output_path)
        self.assertLessEqual(res.output_path.stat().st_size, 500)  # type: ignore[union-attr]

    def test_near_target_convergence_avoids_severe_undershoot_for_100kb_and_50kb(self) -> None:
        rng = random.Random(2026)
        im = Image.new("RGB", (2000, 1400))
        draw = ImageDraw.Draw(im)
        for y in range(0, 1400, 10):
            for x in range(0, 2000, 10):
                draw.rectangle(
                    (x, y, x + 9, y + 9),
                    fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)),
                )
        for ext, fmt in ((".jpg", "JPEG"), (".png", "PNG"), (".webp", "WEBP")):
            src = self.root / f"conv{ext}"
            if fmt == "PNG":
                im.save(str(src), fmt, compress_level=1)
            else:
                im.save(str(src), fmt, quality=98)
            for target in (50 * 1000, 100 * 1000):
                res = self.pipeline.process_single(
                    CompressionJob(
                        source_path=src,
                        target_override=DropTargetOverride(
                            mode=CompressionMode.TARGET_SIZE,
                            target_bytes=target,
                            size_suffix=f"_{target // 1000}KB",
                        ),
                    )
                )
                self.assertEqual(res.status, JobStatus.SUCCESS, f"{ext} target={target}: {res.error_message}")
                self.assertTrue(res.target_met)
                disk_sz = res.output_path.stat().st_size  # type: ignore[union-attr]
                self.assertLessEqual(disk_sz, target)
                if fmt in ("JPEG", "WEBP"):
                    # Continuous quality codecs should converge tightly under target
                    self.assertGreaterEqual(
                        disk_sz,
                        int(target * 0.80),
                        f"{ext} target={target} undershot severely: {disk_sz}",
                    )
                else:
                    # PNG uses discrete palette/scale levels across Pillow/zlib builds
                    self.assertGreaterEqual(
                        disk_sz,
                        int(target * 0.50),
                        f"PNG target={target} collapsed unnecessarily ({res.strategy_used}): {disk_sz}",
                    )
                    if target == 100 * 1000:
                        self.assertIn("s1.0", res.strategy_used, f"PNG downscaled unnecessarily: {res.strategy_used}")
                        self.assertIn("quant256", res.strategy_used)


if __name__ == "__main__":
    unittest.main()
