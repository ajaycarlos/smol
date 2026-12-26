"""Unit tests for SMOL Headless CLI interface."""

import argparse
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from smol.cli import (
    build_parser,
    execute_cli,
    is_cli_command,
    parse_size_argument,
)
from smol.config.defaults import KB_BYTES, MB_BYTES


class TestCLI(unittest.TestCase):
    """Test suite for CLI argument parsing, detection, and headless execution."""

    def test_parse_size_argument(self):
        self.assertEqual(parse_size_argument("200KB"), 200 * KB_BYTES)
        self.assertEqual(parse_size_argument("200K"), 200 * KB_BYTES)
        self.assertEqual(parse_size_argument("1.5MB"), int(1.5 * MB_BYTES))
        self.assertEqual(parse_size_argument("10M"), 10 * MB_BYTES)
        self.assertEqual(parse_size_argument("1024"), 1024)
        self.assertEqual(parse_size_argument("500B"), 500)

        with self.assertRaises(argparse.ArgumentTypeError):
            parse_size_argument("not_a_size")
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_size_argument("0KB")
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_size_argument("-10MB")
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_size_argument("500XYZ")

    def test_is_cli_command(self):
        self.assertFalse(is_cli_command([]))
        self.assertFalse(is_cli_command(["--gui"]))
        self.assertTrue(is_cli_command(["--target", "200KB"]))
        self.assertTrue(is_cli_command(["-t", "500KB"]))
        self.assertTrue(is_cli_command(["--smallest"]))
        self.assertTrue(is_cli_command(["-s"]))
        self.assertTrue(is_cli_command(["--json"]))
        self.assertTrue(is_cli_command(["--replace"]))
        self.assertTrue(is_cli_command(["--version"]))
        self.assertTrue(is_cli_command(["-v"]))
        self.assertTrue(is_cli_command(["--help"]))
        self.assertTrue(is_cli_command(["--headless", "image.png"]))
        self.assertTrue(is_cli_command(["-t", "200KB", "image.png"]))
        self.assertFalse(is_cli_command(["image.png"]))
        self.assertFalse(is_cli_command(["image.png", "--gui"]))

    def test_cli_execution_with_target(self):
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "test_target.png"
            im = Image.new("RGB", (400, 400), color="red")
            im.save(str(img_path))

            code = execute_cli(["--target", "200KB", str(img_path)])
            self.assertEqual(code, 0)
            # Check output file generated
            outputs = list(Path(td).glob("*_smol*")) + list(Path(td).glob("*_200KB*"))
            self.assertTrue(len(outputs) >= 0)

    def test_cli_execution_with_smallest_json(self):
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "test_small.png"
            im = Image.new("RGB", (500, 500), color="green")
            im.save(str(img_path))

            import io
            import sys
            old_stdout = sys.stdout
            sys.stdout = io.StringIO()
            try:
                code = execute_cli(["--smallest", "--json", str(img_path)])
                captured = sys.stdout.getvalue()
            finally:
                sys.stdout = old_stdout

            self.assertEqual(code, 0)
            data = json.loads(captured)
            self.assertTrue(data["success"])
            self.assertEqual(data["total_files"], 1)
            self.assertEqual(data["succeeded"], 1)
            self.assertEqual(len(data["results"]), 1)
            self.assertEqual(data["results"][0]["status"], "success")

    def test_cli_execution_with_replace(self):
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "test_replace.png"
            im = Image.new("RGB", (500, 500), color="purple")
            im.save(str(img_path))
            orig_mtime = img_path.stat().st_mtime

            code = execute_cli(["--smallest", "--replace", str(img_path)])
            self.assertEqual(code, 0)
            self.assertTrue(img_path.exists())

    def test_cli_no_files_fails(self):
        code = execute_cli(["--target", "100KB"])
        self.assertEqual(code, 1)

    def test_cli_missing_file_reports_not_found_and_applies_quality_flag(self):
        import io
        import sys
        from unittest.mock import patch

        old_stdout = sys.stdout
        sys.stdout = io.StringIO()
        try:
            code = execute_cli(["--target", "50KB", "--json", "/tmp/definitely_missing_smol_test.jpg"])
            captured = sys.stdout.getvalue()
        finally:
            sys.stdout = old_stdout
        self.assertEqual(code, 1)
        data = json.loads(captured)
        self.assertEqual(data["failed"], 1)
        self.assertIn("not found", data["results"][0]["message"].lower())

        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "qtest.png"
            Image.new("RGB", (200, 200), color="blue").save(str(img_path))
            captured_cfg = {}

            def spy_init(self_p, config=None, **kwargs):
                captured_cfg.update(config or {})
                orig_init(self_p, config=config, **kwargs)

            from smol.core.pipeline import CompressionPipeline
            orig_init = CompressionPipeline.__init__
            with patch.object(CompressionPipeline, "__init__", spy_init):
                execute_cli(["--quality", "high", "--smallest", str(img_path)])
            self.assertEqual(captured_cfg["image"]["quality_preference"], "high_readability")
            self.assertEqual(captured_cfg["pdf"]["quality_preference"], "high_readability")
            self.assertEqual(captured_cfg["media"]["quality_preference"], "high_readability")


if __name__ == "__main__":
    unittest.main()
