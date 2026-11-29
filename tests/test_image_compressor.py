"""Unit tests for ImageCompressor safety guarantees and target behavior."""

import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from smol.core.image_compressor import ImageCompressor
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    CompressionSettings,
    FileType,
    JobStatus,
    QualityPreference,
)
from smol.utils.file_ops import TempFileManager


def _make_textured_image(path: Path, size=(1200, 900), fmt="JPEG", quality=98, mode="RGB") -> Path:
    rng = random.Random(42)
    img = Image.new(mode, size)
    draw = ImageDraw.Draw(img)
    for _ in range(450):
        x0 = rng.randint(0, size[0] - 40)
        y0 = rng.randint(0, size[1] - 40)
        x1 = x0 + rng.randint(20, 140)
        y1 = y0 + rng.randint(20, 140)
        if mode == "RGBA":
            color = (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255), 220)
        else:
            color = (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255))
        draw.rectangle((x0, y0, x1, y1), fill=color)
    if fmt == "PNG":
        img.save(str(path), format="PNG", compress_level=1)
    else:
        img.save(str(path), format=fmt, quality=quality)
    return path


class TestImageCompressor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.temp_mgr = TempFileManager()
        self.compressor = ImageCompressor(temp_manager=self.temp_mgr)

    def tearDown(self) -> None:
        self.temp_mgr.cleanup_all()
        self._tmp.cleanup()

    def test_skips_when_original_already_smaller_than_target(self) -> None:
        src = self.root / "tiny.jpg"
        Image.new("RGB", (64, 64), (30, 60, 90)).save(str(src), "JPEG", quality=80)
        out = self.root / "tiny_smol.jpg"

        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        settings = CompressionSettings(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=200 * 1024,
        )
        res = self.compressor.compress_job(job, settings)
        self.assertEqual(res.status, JobStatus.SKIPPED)
        self.assertTrue(res.skipped_already_smaller)
        self.assertTrue(res.target_met)
        self.assertFalse(out.exists())

    def test_compresses_jpeg_within_target_ceiling_without_temp_leaks(self) -> None:
        src = _make_textured_image(self.root / "large.jpg", size=(1400, 1000), fmt="JPEG", quality=98)
        orig_size = src.stat().st_size
        target = max(15 * 1024, orig_size // 3)
        out = self.root / "large_smol.jpg"

        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        settings = CompressionSettings(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=target,
            quality_preference=QualityPreference.BALANCED,
        )
        res = self.compressor.compress_job(job, settings)
        self.assertEqual(res.status, JobStatus.SUCCESS)
        self.assertTrue(res.target_met)
        self.assertTrue(out.exists())
        self.assertLessEqual(res.compressed_size, target)
        self.assertLess(res.compressed_size, orig_size)
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_honestly_reports_warning_when_target_unreachable_without_destroying_legibility(self) -> None:
        src = _make_textured_image(self.root / "dense.jpg", size=(1200, 900), fmt="JPEG", quality=98)
        out = self.root / "dense_smol.jpg"

        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        # Unreasonably tiny 2 KB ceiling with high readability floor
        settings = CompressionSettings(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=2048,
            quality_preference=QualityPreference.HIGH_READABILITY,
        )
        res = self.compressor.compress_job(job, settings)
        self.assertEqual(res.status, JobStatus.WARNING)
        self.assertFalse(res.target_met)
        self.assertTrue(out.exists())
        self.assertLess(res.compressed_size, res.original_size)
        self.assertIn("without hurting legibility", res.summary_message.lower())

    def test_supports_rgba_png_and_webp(self) -> None:
        png_src = _make_textured_image(self.root / "alpha.png", size=(600, 400), fmt="PNG", mode="RGBA")
        png_out = self.root / "alpha_smol.png"
        png_job = CompressionJob(source_path=png_src, output_path=png_out, file_type=FileType.IMAGE)
        res_png = self.compressor.compress_job(
            png_job,
            CompressionSettings(mode=CompressionMode.SMALLEST, quality_preference=QualityPreference.BALANCED),
        )
        self.assertIn(res_png.status, (JobStatus.SUCCESS, JobStatus.SKIPPED))

        webp_src = _make_textured_image(self.root / "pic.webp", size=(900, 600), fmt="WEBP", quality=98)
        webp_out = self.root / "pic_smol.webp"
        webp_job = CompressionJob(source_path=webp_src, output_path=webp_out, file_type=FileType.IMAGE)
        res_webp = self.compressor.compress_job(
            webp_job,
            CompressionSettings(mode=CompressionMode.SMALLEST, quality_preference=QualityPreference.MAX_COMPACT),
        )
        self.assertEqual(res_webp.status, JobStatus.SUCCESS)
        self.assertTrue(webp_out.exists())
        self.assertLess(res_webp.compressed_size, res_webp.original_size)

    def test_never_outputs_bloated_file_if_already_tiny(self) -> None:
        # Create a 1-color tiny PNG at max compression; re-encoding shouldn't bloat it
        src = self.root / "flat.png"
        Image.new("RGB", (64, 64), (0, 0, 0)).save(str(src), "PNG", optimize=True, compress_level=9)
        out = self.root / "flat_smol.png"
        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        settings = CompressionSettings(
            mode=CompressionMode.SMALLEST,
            quality_preference=QualityPreference.HIGH_READABILITY,
        )
        res = self.compressor.compress_job(job, settings)
        self.assertLessEqual(res.compressed_size, res.original_size)
        if res.kept_smaller_original:
            self.assertFalse(out.exists())

    def test_cancellation_aborts_cleanly_without_leaving_output(self) -> None:
        src = _make_textured_image(self.root / "cancel.jpg", size=(800, 600), fmt="JPEG")
        out = self.root / "cancel_smol.jpg"
        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        settings = CompressionSettings(mode=CompressionMode.TARGET_SIZE, target_bytes=20 * 1024)
        res = self.compressor.compress_job(job, settings, is_cancelled=lambda: True)
        self.assertEqual(res.status, JobStatus.CANCELLED)
        self.assertFalse(out.exists())
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_strict_target_ceiling_enforced_over_near_miss(self) -> None:
        src = _make_textured_image(
            self.root / "strict_ceiling.jpg",
            size=(1600, 1200),
            fmt="JPEG",
            quality=96,
        )
        target = 50 * 1024
        out = self.root / "strict_ceiling_50KB.jpg"

        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        settings = CompressionSettings(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=target,
            quality_preference=QualityPreference.BALANCED,
        )
        res = self.compressor.compress_job(job, settings)
        self.assertEqual(res.status, JobStatus.SUCCESS)
        self.assertTrue(res.target_met)
        self.assertTrue(out.exists())
        self.assertLessEqual(res.compressed_size, target)
        self.assertLessEqual(out.stat().st_size, target)

    def test_smallest_mode_pushes_deeper_instead_of_stopping_early(self) -> None:
        # Save at q=80 (~150-220 KB) so naive q=74 full-res would barely reduce it
        src = _make_textured_image(
            self.root / "already_q80.jpg",
            size=(1400, 1050),
            fmt="JPEG",
            quality=80,
        )
        orig_size = src.stat().st_size
        out = self.root / "already_q80_smallest.jpg"

        job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
        settings = CompressionSettings(
            mode=CompressionMode.SMALLEST,
            quality_preference=QualityPreference.BALANCED,
        )
        res = self.compressor.compress_job(job, settings)
        self.assertEqual(res.status, JobStatus.SUCCESS)
        self.assertTrue(out.exists())
        # Must achieve substantial reduction rather than a tiny few-KB drop
        self.assertLess(res.compressed_size, int(orig_size * 0.55))

    def test_strict_target_ceiling_across_all_sizes_and_repeated_runs(self) -> None:
        rng = random.Random(314)
        # High-detail 2600x1800 image (>1.5 MB JPEG, >220 KB PNG)
        img = Image.new("RGB", (2600, 1800))
        draw = ImageDraw.Draw(img)
        for y in range(0, 1800, 12):
            for x in range(0, 2600, 12):
                draw.rectangle(
                    (x, y, x + 11, y + 11),
                    fill=(rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)),
                )

        jpg_src = self.root / "universal.jpg"
        img.save(str(jpg_src), "JPEG", quality=98)
        jpg_orig_bytes = jpg_src.read_bytes()

        png_src = self.root / "universal.png"
        img.save(str(png_src), "PNG", compress_level=1)

        # Indexed ("P") PNG must also re-quantize/scale down cleanly under strict ceiling
        indexed_png_src = self.root / "indexed.png"
        img.quantize(colors=256, method=0).save(str(indexed_png_src), "PNG", compress_level=1)

        jpg_targets = [
            50 * 1000,
            100 * 1000,
            200 * 1000,
            500 * 1000,
            1000 * 1000,
            75 * 1000,   # custom
            350 * 1000,  # custom
        ]
        for target in jpg_targets:
            for run_idx in range(2):
                out = self.root / f"universal_{target}_run{run_idx}.jpg"
                job = CompressionJob(source_path=jpg_src, output_path=out, file_type=FileType.IMAGE)
                res = self.compressor.compress_job(
                    job,
                    CompressionSettings(
                        mode=CompressionMode.TARGET_SIZE,
                        target_bytes=target,
                        quality_preference=QualityPreference.BALANCED,
                    ),
                )
                self.assertEqual(res.status, JobStatus.SUCCESS, f"Failed for JPEG {target} run {run_idx}: {res.summary_message}")
                self.assertTrue(res.target_met)
                self.assertTrue(out.exists())
                disk_bytes = out.stat().st_size
                self.assertEqual(res.compressed_size, disk_bytes)
                self.assertLessEqual(disk_bytes, target)
                self.assertLess(disk_bytes, len(jpg_orig_bytes))

        # Test PNG and indexed PNG at tight and medium targets
        for src in (png_src, indexed_png_src):
            for target in (50 * 1000, 100 * 1000, 200 * 1000, 75 * 1000):
                out = self.root / f"{src.stem}_{target}.png"
                job = CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE)
                res = self.compressor.compress_job(
                    job,
                    CompressionSettings(
                        mode=CompressionMode.TARGET_SIZE,
                        target_bytes=target,
                        quality_preference=QualityPreference.BALANCED,
                    ),
                )
                self.assertIn(res.status, (JobStatus.SUCCESS, JobStatus.SKIPPED), f"Failed for {src.name} {target}: {res.summary_message}")
                self.assertTrue(res.target_met)
                effective_size = out.stat().st_size if out.exists() else res.compressed_size
                self.assertLessEqual(effective_size, target)

        self.assertEqual(jpg_src.read_bytes(), jpg_orig_bytes)
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_decimal_50_3kb_nearmiss_not_skipped_and_post_guard_steps_down(self) -> None:
        # Build a ~50.3 kB (50,300-byte) JPEG that would falsely pass 50 * 1024 (51,200)
        # under a KiB-vs-kB mismatch, and verify strict <= 50,000 byte enforcement.
        base = _make_textured_image(self.root / "base.jpg", size=(1000, 750), fmt="JPEG", quality=92)
        src = self.root / "whatsapp_100KB.jpg"
        with Image.open(str(base)) as im:
            rgb = im.convert("RGB")
            chosen_bytes = None
            for q in range(25, 95):
                probe = self.root / "probe.jpg"
                rgb.save(str(probe), "JPEG", quality=q, optimize=True)
                sz = probe.stat().st_size
                if 50150 <= sz <= 50900:
                    chosen_bytes = probe.read_bytes()
                    break
            if chosen_bytes is None:
                # Fallback: save smaller and pad JPEG comment/data before EOI if needed
                probe = self.root / "probe.jpg"
                rgb.resize((720, 540)).save(str(probe), "JPEG", quality=65, optimize=True)
                raw = probe.read_bytes()
                if len(raw) <= 50100:
                    pad_len = 50300 - len(raw)
                    chosen_bytes = raw + b"\x00" * pad_len
                else:
                    chosen_bytes = raw
        src.write_bytes(chosen_bytes)
        self.assertGreater(src.stat().st_size, 50000)

        out = self.root / "whatsapp_100KB_50KB.jpg"
        res = self.compressor.compress_job(
            CompressionJob(source_path=src, output_path=out, file_type=FileType.IMAGE),
            CompressionSettings(
                mode=CompressionMode.TARGET_SIZE,
                target_bytes=50 * 1000,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertEqual(res.status, JobStatus.SUCCESS)
        self.assertFalse(res.skipped_already_smaller)
        self.assertTrue(res.target_met)
        self.assertTrue(out.exists())
        self.assertLessEqual(out.stat().st_size, 50 * 1000)

        # Also test post-search ceiling guard directly when _compress_to_target returns > target_bytes
        src_heavy = _make_textured_image(self.root / "heavy_guard.jpg", size=(1200, 900), fmt="JPEG", quality=96)
        out_guard = self.root / "heavy_guard_50KB.jpg"

        def fake_over_target(*args, **kwargs):
            over_tmp = self.temp_mgr.create_temp_file(suffix=".jpg")
            kwargs["temp_candidates"].append(over_tmp)
            over_tmp.write_bytes(b"\xff\xd8" + b"x" * 50300)
            return over_tmp, 50302, "mock_over_target"

        with patch.object(
            self.compressor,
            "_compress_to_target",
            side_effect=fake_over_target,
        ):
            res_guard = self.compressor.compress_job(
                CompressionJob(source_path=src_heavy, output_path=out_guard, file_type=FileType.IMAGE),
                CompressionSettings(
                    mode=CompressionMode.TARGET_SIZE,
                    target_bytes=50 * 1000,
                    quality_preference=QualityPreference.BALANCED,
                ),
            )
        self.assertEqual(res_guard.status, JobStatus.SUCCESS)
        self.assertTrue(res_guard.target_met)
        self.assertTrue(out_guard.exists())
        self.assertLessEqual(out_guard.stat().st_size, 50 * 1000)
        self.assertEqual(len(self.temp_mgr._paths), 0)

    def test_smallest_mode_pushes_300kb_image_below_50kb_without_stopping_early(self) -> None:
        src = _make_textured_image(
            self.root / "around_300kb.jpg",
            size=(1800, 1350),
            fmt="JPEG",
            quality=97,
        )
        orig_size = src.stat().st_size
        self.assertGreater(orig_size, 250 * 1000)

        out_smallest = self.root / "around_300kb_smallest.jpg"
        res_small = self.compressor.compress_job(
            CompressionJob(source_path=src, output_path=out_smallest, file_type=FileType.IMAGE),
            CompressionSettings(
                mode=CompressionMode.SMALLEST,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertEqual(res_small.status, JobStatus.SUCCESS)
        self.assertTrue(out_smallest.exists())
        self.assertLess(res_small.compressed_size, 50 * 1000)

        # Also verify ~20KB tight compression is achievable cleanly on textured JPEG & PNG
        out_20kb_jpg = self.root / "around_300kb_20KB.jpg"
        res_20_jpg = self.compressor.compress_job(
            CompressionJob(source_path=src, output_path=out_20kb_jpg, file_type=FileType.IMAGE),
            CompressionSettings(
                mode=CompressionMode.TARGET_SIZE,
                target_bytes=20 * 1000,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertEqual(res_20_jpg.status, JobStatus.SUCCESS)
        self.assertTrue(res_20_jpg.target_met)
        self.assertLessEqual(out_20kb_jpg.stat().st_size, 20 * 1000)

        rng_png = random.Random(79)
        png_img = Image.new("RGBA", (1200, 900))
        png_draw = ImageDraw.Draw(png_img)
        for y in range(0, 900, 14):
            for x in range(0, 1200, 14):
                png_draw.rectangle(
                    (x, y, x + 13, y + 13),
                    fill=(rng_png.randint(0, 255), rng_png.randint(0, 255), rng_png.randint(0, 255), 255),
                )
        png_src = self.root / "tight_png.png"
        png_img.save(str(png_src), "PNG", compress_level=1)
        self.assertGreater(png_src.stat().st_size, 50 * 1000)
        out_25kb_png = self.root / "tight_png_25KB.png"
        res_25_png = self.compressor.compress_job(
            CompressionJob(source_path=png_src, output_path=out_25kb_png, file_type=FileType.IMAGE),
            CompressionSettings(
                mode=CompressionMode.TARGET_SIZE,
                target_bytes=25 * 1000,
                quality_preference=QualityPreference.BALANCED,
            ),
        )
        self.assertEqual(res_25_png.status, JobStatus.SUCCESS)
        self.assertTrue(res_25_png.target_met)
        self.assertLessEqual(out_25kb_png.stat().st_size, 25 * 1000)


if __name__ == "__main__":
    unittest.main()
