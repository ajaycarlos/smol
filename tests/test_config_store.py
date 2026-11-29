"""Unit tests for ConfigStore persistence, trigger_key normalization, and paths."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from smol.config.defaults import DEFAULT_CONFIG, DEFAULT_DWELL_MS
from smol.config.store import (
    ConfigStore,
    apply_custom_target_to_config,
    compute_target_bytes,
    format_trigger_key_label,
    get_default_config_path,
    normalize_trigger_key,
)


class TestConfigStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_missing_returns_defaults_with_ctrl_and_dwell(self) -> None:
        store = ConfigStore(self.root / "config.json")
        cfg = store.load()
        self.assertEqual(cfg["trigger_key"], "ctrl")
        self.assertEqual(cfg["dwell_ms"], DEFAULT_DWELL_MS)
        self.assertEqual(cfg["image"]["target_bytes"], 200 * 1000)
        self.assertEqual(cfg["pdf"]["target_bytes"], 500 * 1000)

    def test_save_and_reload_custom_trigger_key_roundtrip(self) -> None:
        path = self.root / "nested" / "config.json"
        store = ConfigStore(path)
        cfg = dict(DEFAULT_CONFIG)
        cfg["trigger_key"] = "Alt"
        cfg["dwell_ms"] = 350
        cfg["image"] = {
            "mode": "target_size",
            "preset": "Custom",
            "custom_value": 1.5,
            "custom_unit": "MB",
            "quality_preference": "high_readability",
            "preserve_metadata": True,
        }
        saved = store.save(cfg)
        self.assertEqual(saved["trigger_key"], "alt")
        self.assertEqual(saved["dwell_ms"], 350)
        self.assertEqual(saved["image"]["target_bytes"], int(1.5 * 1000 * 1000))

        # Custom function key persistence
        cfg["trigger_key"] = "F8"
        store.save(cfg)
        reloaded = ConfigStore(path).load()
        self.assertEqual(reloaded["trigger_key"], "f8")
        self.assertEqual(reloaded["image"]["quality_preference"], "high_readability")
        self.assertTrue(reloaded["image"]["preserve_metadata"])

    def test_migrates_legacy_activation_key_and_sanitizes_reserved_keys(self) -> None:
        path = self.root / "legacy.json"
        path.write_text('{"activation_key": "Shift"}', encoding="utf-8")
        migrated = ConfigStore(path).load()
        self.assertEqual(migrated["trigger_key"], "shift")
        self.assertNotIn("activation_key", migrated)

        self.assertEqual(normalize_trigger_key("esc"), "ctrl")
        self.assertEqual(normalize_trigger_key(""), "ctrl")
        self.assertEqual(format_trigger_key_label("ctrl_l"), "Left Ctrl")
        self.assertEqual(format_trigger_key_label("f8"), "F8")

    def test_corrupted_json_falls_back_to_defaults(self) -> None:
        path = self.root / "bad.json"
        path.write_text("{broken json", encoding="utf-8")
        cfg = ConfigStore(path).load()
        self.assertEqual(cfg["trigger_key"], "ctrl")
        self.assertEqual(cfg["output_suffix"], "_smol")

    def test_sanitizes_invalid_values(self) -> None:
        path = self.root / "dirty.json"
        store = ConfigStore(path)
        saved = store.save(
            {
                "trigger_key": "esc",
                "dwell_ms": 5,
                "output_suffix": "../bad",
                "theme": "neon",
                "image": {"mode": "bogus", "quality_preference": "ultra", "custom_value": -10},
            }
        )
        self.assertEqual(saved["trigger_key"], "ctrl")
        self.assertEqual(saved["dwell_ms"], 100)
        self.assertNotIn("/", saved["output_suffix"])
        self.assertEqual(saved["theme"], "auto")
        self.assertEqual(saved["image"]["mode"], "target_size")
        self.assertEqual(saved["image"]["quality_preference"], "balanced")

    def test_platform_default_config_paths(self) -> None:
        with patch("smol.config.store.sys.platform", "win32"), patch.dict(
            os.environ, {"APPDATA": r"C:\Users\Test\AppData\Roaming"}, clear=False
        ):
            win_path = get_default_config_path()
            self.assertTrue(str(win_path).endswith(os.path.join("SMOL", "config.json")))

        with patch("smol.config.store.sys.platform", "linux"), patch.dict(
            os.environ, {"XDG_CONFIG_HOME": "/tmp/xdg_cfg"}, clear=False
        ):
            linux_path = get_default_config_path()
            self.assertEqual(linux_path, Path("/tmp/xdg_cfg/smol/config.json"))

    def test_compute_target_bytes(self) -> None:
        self.assertEqual(compute_target_bytes("50 KB", 10, "KB"), 50 * 1000)
        self.assertEqual(compute_target_bytes("1 MB", 10, "KB"), 1000 * 1000)
        self.assertEqual(compute_target_bytes("Custom", 250, "KB"), 250 * 1000)
        self.assertEqual(compute_target_bytes("Custom", 2, "MB"), 2 * 1000 * 1000)

    def test_custom_target_persistence_and_sync(self) -> None:
        path = self.root / "custom_target.json"
        store = ConfigStore(path)
        cfg = store.load()
        self.assertFalse(cfg["custom_target"]["configured"])

        updated = apply_custom_target_to_config(cfg, 75.0, "KB")
        saved = store.save(updated)
        self.assertTrue(saved["custom_target"]["configured"])
        self.assertEqual(saved["custom_target"]["value"], 75.0)
        self.assertEqual(saved["custom_target"]["unit"], "KB")
        self.assertEqual(saved["custom_target"]["target_bytes"], 75 * 1000)
        self.assertEqual(saved["image"]["custom_value"], 75.0)
        self.assertEqual(saved["pdf"]["custom_value"], 75.0)
        # Default preset target_bytes remains intact
        self.assertEqual(saved["image"]["target_bytes"], 200 * 1000)

        reloaded = ConfigStore(path).load()
        self.assertTrue(reloaded["custom_target"]["configured"])
        self.assertEqual(reloaded["custom_target"]["target_bytes"], 75 * 1000)

    def test_donut_scale_defaults_roundtrip_and_sanitization(self) -> None:
        path = self.root / "donut_scale.json"
        store = ConfigStore(path)
        cfg = store.load()
        self.assertEqual(cfg["donut_scale"], 1.0)

        cfg["donut_scale"] = 1.35
        saved = store.save(cfg)
        self.assertEqual(saved["donut_scale"], 1.35)
        self.assertEqual(ConfigStore(path).load()["donut_scale"], 1.35)

        # Clamps out-of-range and invalid values cleanly
        self.assertEqual(store.save({"donut_scale": 0.2})["donut_scale"], 0.7)
        self.assertEqual(store.save({"donut_scale": 3.0})["donut_scale"], 1.5)
        self.assertEqual(store.save({"donut_scale": "invalid"})["donut_scale"], 1.0)
        self.assertEqual(store.save({"donut_scale": float("nan")})["donut_scale"], 1.0)


if __name__ == "__main__":
    unittest.main()
