"""Tests for cross-platform uninstallation, deeply nested UI uninstall, and canonical donut assets."""

import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from smol.ui.donut_overlay import DonutOverlay
from smol.ui.main_window import MainWindow
from smol.utils.uninstaller import (
    InstallContext,
    collect_uninstall_targets,
    detect_install_context,
    perform_uninstall,
)


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestUninstallerAndAssets(unittest.TestCase):
    def setUp(self) -> None:
        self._app = _ensure_qapp()

    def test_linux_uninstall_removes_config_lock_autostart_shortcuts_and_user_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            cfg_dir = home / ".config" / "smol"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "config.json"
            lock_file = cfg_dir / "smol.lock"
            cfg_file.write_text('{"trigger_key": "ctrl"}', encoding="utf-8")
            lock_file.write_text('{"pid": 12345}', encoding="utf-8")

            autostart = home / ".config" / "autostart" / "smol.desktop"
            autostart.parent.mkdir(parents=True)
            autostart.write_text("[Desktop Entry]\nName=SMOL\n", encoding="utf-8")

            desktop_entry = home / ".local" / "share" / "applications" / "smol.desktop"
            desktop_entry.parent.mkdir(parents=True)
            desktop_entry.write_text("[Desktop Entry]\nName=SMOL\n", encoding="utf-8")

            bin_link = home / ".local" / "bin" / "smol"
            bin_link.parent.mkdir(parents=True)
            bin_link.write_text("#!/bin/sh\n", encoding="utf-8")

            icon_png = home / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "smol.png"
            icon_png.parent.mkdir(parents=True)
            icon_png.write_bytes(b"png")

            user_bundle = home / ".local" / "share" / "smol"
            user_bundle.mkdir(parents=True)
            (user_bundle / "smol").write_text("bin", encoding="utf-8")

            ctx = InstallContext(
                platform="linux",
                is_frozen=False,
                is_source_checkout=False,
                install_dir=None,
                inno_uninstaller=None,
                is_system_deb=False,
            )

            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local" / "share")}):
                plan = collect_uninstall_targets(
                    context=ctx,
                    config_file=cfg_file,
                    home_dir=home,
                )
                result = perform_uninstall(
                    plan,
                    remove_config=True,
                    remove_registry=False,
                    launch_deferred_cleanup=False,
                )

            self.assertEqual(result.errors, [])
            self.assertFalse(cfg_dir.exists())
            self.assertFalse(autostart.exists())
            self.assertFalse(desktop_entry.exists())
            self.assertFalse(bin_link.exists())
            self.assertFalse(icon_png.exists())
            self.assertFalse(user_bundle.exists())

    def test_uninstall_can_preserve_config_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            cfg_dir = home / ".config" / "smol"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "config.json"
            lock_file = cfg_dir / "smol.lock"
            cfg_file.write_text('{"trigger_key": "alt"}', encoding="utf-8")
            lock_file.write_text('{"pid": 999}', encoding="utf-8")

            ctx = InstallContext(
                platform="linux",
                is_frozen=False,
                is_source_checkout=True,
                install_dir=None,
                inno_uninstaller=None,
                is_system_deb=False,
            )
            plan = collect_uninstall_targets(context=ctx, config_file=cfg_file, home_dir=home)
            result = perform_uninstall(plan, remove_config=False, launch_deferred_cleanup=False)

            self.assertEqual(result.errors, [])
            self.assertTrue(cfg_file.exists())
            self.assertFalse(lock_file.exists())
            self.assertTrue(any("source checkout" in n.lower() for n in result.manual_notes))

    def test_windows_uninstall_plan_and_registry_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "Users" / "test"
            appdata = home / "AppData" / "Roaming"
            cfg_dir = appdata / "SMOL"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "config.json"
            lock_file = cfg_dir / "smol.lock"
            cfg_file.write_text("{}", encoding="utf-8")
            lock_file.write_text("{}", encoding="utf-8")

            start_menu = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "SMOL"
            start_menu.mkdir(parents=True)
            lnk = start_menu / "SMOL.lnk"
            lnk.write_bytes(b"lnk")

            desktop_lnk = home / "Desktop" / "SMOL.lnk"
            desktop_lnk.parent.mkdir(parents=True)
            desktop_lnk.write_bytes(b"lnk")

            ctx = InstallContext(
                platform="win32",
                is_frozen=True,
                is_source_checkout=False,
                install_dir=root / "ProgramFiles" / "SMOL",
                inno_uninstaller=None,
                is_system_deb=False,
            )

            with patch("smol.utils.uninstaller._has_windows_run_entry", return_value=True), patch(
                "smol.utils.uninstaller._remove_windows_run_entry", return_value=True
            ) as rm_reg, patch(
                "smol.utils.uninstaller._has_windows_context_menu_entry", return_value=True
            ), patch(
                "smol.utils.uninstaller._remove_windows_context_menu_entry", return_value=True
            ) as rm_ctx_menu:
                plan = collect_uninstall_targets(
                    context=ctx,
                    config_file=cfg_file,
                    home_dir=home,
                    appdata_dir=appdata,
                    user_profile_dir=home,
                )
                self.assertTrue(plan.windows_run_key_present)
                self.assertTrue(plan.windows_context_menu_present)
                result = perform_uninstall(
                    plan,
                    remove_config=True,
                    remove_registry=True,
                    launch_deferred_cleanup=False,
                )

            rm_reg.assert_called_once()
            rm_ctx_menu.assert_called_once()
            self.assertFalse(cfg_dir.exists())
            self.assertFalse(lnk.exists())
            self.assertFalse(desktop_lnk.exists())
            self.assertEqual(len(result.removed_registry_entries), 2)

    def test_linux_uninstall_comprehensive_shortcuts_and_system_deb_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            xdg_data = home / ".local" / "share"
            xdg_config = home / ".config"
            cfg_dir = xdg_config / "smol"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "config.json"
            cfg_file.write_text("{}", encoding="utf-8")

            # KDE Dolphin servicemenu
            kde_menu = xdg_data / "kio" / "servicemenus" / "smol-compress.desktop"
            kde_menu.parent.mkdir(parents=True)
            kde_menu.write_text("[Desktop Entry]\n", encoding="utf-8")

            # Nautilus script
            nautilus_script = xdg_data / "nautilus" / "scripts" / "Compress with SMOL"
            nautilus_script.parent.mkdir(parents=True)
            nautilus_script.write_text("#!/bin/sh\n", encoding="utf-8")

            # AppImage integration desktop entry
            appimage_desktop = xdg_data / "applications" / "appimagekit_12345-smol.desktop"
            appimage_desktop.parent.mkdir(parents=True)
            appimage_desktop.write_text("[Desktop Entry]\n", encoding="utf-8")

            # Metainfo file
            metainfo_xml = xdg_data / "metainfo" / "smol.appdata.xml"
            metainfo_xml.parent.mkdir(parents=True)
            metainfo_xml.write_text("<component></component>", encoding="utf-8")

            # System deb context
            ctx = InstallContext(
                platform="linux",
                is_frozen=False,
                is_source_checkout=False,
                install_dir=Path("/opt/smol"),
                inno_uninstaller=None,
                is_system_deb=True,
            )

            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg_config), "XDG_DATA_HOME": str(xdg_data)}), patch(
                "smol.utils.uninstaller.update_linux_desktop_caches"
            ) as mock_caches:
                plan = collect_uninstall_targets(context=ctx, config_file=cfg_file, home_dir=home)
                self.assertIn(kde_menu, plan.shortcut_files)
                self.assertIn(nautilus_script, plan.shortcut_files)
                self.assertIn(appimage_desktop, plan.shortcut_files)
                self.assertIn(metainfo_xml, plan.shortcut_files)

                result = perform_uninstall(plan, remove_config=True, remove_registry=False, launch_deferred_cleanup=False)

                mock_caches.assert_called_once()
                # Verify KDE, Nautilus, AppImage, and metainfo files were cleanly unlinked
                self.assertFalse(kde_menu.exists())
                self.assertFalse(nautilus_script.exists())
                self.assertFalse(appimage_desktop.exists())
                self.assertFalse(metainfo_xml.exists())

                # Verify system deb masking desktop entry was generated
                masked_entry = xdg_data / "applications" / "smol.desktop"
                self.assertTrue(masked_entry.is_file())
                masked_content = masked_entry.read_text(encoding="utf-8")
                self.assertIn("NoDisplay=true", masked_content)
                self.assertIn("Hidden=true", masked_content)

    def test_detect_install_context_recognizes_source_checkout(self) -> None:
        ctx = detect_install_context(is_frozen=False)
        self.assertTrue(ctx.is_source_checkout)
        self.assertFalse(ctx.is_frozen)

    def test_main_window_uninstall_option_is_deeply_nested_and_hidden_by_default(self) -> None:
        win = MainWindow()
        self.addCleanup(win.close)

        # Collapsed by default inside Engines & About
        self.assertFalse(win.advanced_toggle_btn.isChecked())
        self.assertFalse(win.advanced_maintenance_card.isVisible())

        # Expanding reveals Uninstall SMOL button
        win.advanced_toggle_btn.setChecked(True)
        self.assertFalse(win.advanced_maintenance_card.isHidden())
        self.assertIn("Uninstall SMOL", win.uninstall_btn.text())

    def test_canonical_donut_proportions_match_across_assets_and_overlay(self) -> None:
        canonical_ratio = DonutOverlay._CORE_THICKNESS / DonutOverlay._CORE_RADIUS

        repo_root = Path(__file__).resolve().parents[1]
        for svg_rel in ("assets/icons/smol_mark.svg", "assets/brand/smol_wordmark_dark.svg", "assets/brand/smol_wordmark_light.svg"):
            svg_path = repo_root / svg_rel
            self.assertTrue(svg_path.is_file(), f"Missing SVG asset: {svg_path}")
            content = svg_path.read_text(encoding="utf-8")
            m = re.search(r'r="([0-9.]+)"[^>]*stroke="url\(#(?:smolGradA|ring)\)"[^>]*stroke-width="([0-9.]+)"', content)
            self.assertIsNotNone(m, f"Could not find canonical ring stroke in {svg_rel}")
            radius = float(m.group(1))
            stroke_w = float(m.group(2))
            self.assertAlmostEqual(stroke_w / radius, canonical_ratio, delta=0.005)

        for png_rel in (
            "assets/icons/smol_app_icon.png",
            "assets/icons/smol_app_icon_256.png",
            "assets/icons/smol_tray.png",
            "assets/icons/smol_donut_ring.png",
            "assets/icons/smol.ico",
            "assets/brand/smol_hero_banner.png",
            "assets/social/github_social_preview.png",
        ):
            p = repo_root / png_rel
            self.assertTrue(p.is_file() and p.stat().st_size > 0, f"Missing or empty asset: {p}")


if __name__ == "__main__":
    unittest.main()
