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
    find_linux_privilege_escalator,
    perform_uninstall,
    purge_linux_system_deb,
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

    def test_linux_uninstall_comprehensive_shortcuts_and_system_deb_clean_purge(self) -> None:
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
            ) as mock_caches, patch(
                "smol.utils.uninstaller.purge_linux_system_deb",
                return_value=(True, "Successfully purged package 'smol' via pkexec."),
            ) as mock_purge:
                plan = collect_uninstall_targets(context=ctx, config_file=cfg_file, home_dir=home)
                self.assertIn(kde_menu, plan.shortcut_files)
                self.assertIn(nautilus_script, plan.shortcut_files)
                self.assertIn(appimage_desktop, plan.shortcut_files)
                self.assertIn(metainfo_xml, plan.shortcut_files)
                self.assertIn("Administrator privilege will be requested", plan.manual_notes[0])

                result = perform_uninstall(plan, remove_config=True, remove_registry=False, launch_deferred_cleanup=False)

                mock_purge.assert_called_once_with(package_name="smol")
                mock_caches.assert_called()
                # Verify KDE, Nautilus, AppImage, and metainfo files were cleanly unlinked
                self.assertFalse(kde_menu.exists())
                self.assertFalse(nautilus_script.exists())
                self.assertFalse(appimage_desktop.exists())
                self.assertFalse(metainfo_xml.exists())
                self.assertIn("Successfully purged package 'smol' via pkexec.", result.removed_paths)
                self.assertEqual(result.errors, [])

                # Verify masking desktop entry was NOT left behind because package was cleanly purged
                masked_entry = xdg_data / "applications" / "smol.desktop"
                self.assertFalse(masked_entry.exists())

    def test_linux_uninstall_system_deb_escalation_failure_falls_back_to_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            xdg_data = home / ".local" / "share"
            xdg_config = home / ".config"
            cfg_dir = xdg_config / "smol"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "config.json"
            cfg_file.write_text("{}", encoding="utf-8")

            ctx = InstallContext(
                platform="linux",
                is_frozen=False,
                is_source_checkout=False,
                install_dir=Path("/opt/smol"),
                inno_uninstaller=None,
                is_system_deb=True,
            )

            error_msg = (
                "Administrator privilege was declined or package purge failed (pkexec returned 126).\n\n"
                "To finish removing SMOL, run this command in a terminal:\n"
                "  sudo apt purge -y smol  (or: sudo dpkg -P smol)"
            )
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg_config), "XDG_DATA_HOME": str(xdg_data)}), patch(
                "smol.utils.uninstaller.update_linux_desktop_caches"
            ), patch(
                "smol.utils.uninstaller.purge_linux_system_deb",
                return_value=(False, error_msg),
            ):
                plan = collect_uninstall_targets(context=ctx, config_file=cfg_file, home_dir=home)
                result = perform_uninstall(plan, remove_config=True, remove_registry=False, launch_deferred_cleanup=False)

                self.assertIn(error_msg, result.errors)
                # When privilege escalation is declined, masking is applied as fallback
                masked_entry = xdg_data / "applications" / "smol.desktop"
                self.assertTrue(masked_entry.is_file())
                masked_content = masked_entry.read_text(encoding="utf-8")
                self.assertIn("NoDisplay=true", masked_content)
                self.assertIn("Hidden=true", masked_content)

    def test_find_linux_privilege_escalator(self) -> None:
        with patch("shutil.which", side_effect=lambda x: "/usr/bin/pkexec" if x == "pkexec" else None):
            self.assertEqual(find_linux_privilege_escalator(), "/usr/bin/pkexec")
        with patch("shutil.which", side_effect=lambda x: "/usr/bin/gksudo" if x == "gksudo" else None):
            self.assertEqual(find_linux_privilege_escalator(), "/usr/bin/gksudo")
        with patch("shutil.which", return_value=None):
            self.assertIsNone(find_linux_privilege_escalator())

    def test_purge_linux_system_deb_pkexec_apt_success(self) -> None:
        mock_proc = type("Proc", (), {"returncode": 0, "stdout": "Purged", "stderr": ""})()
        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), patch(
            "subprocess.run", return_value=mock_proc
        ) as mock_run:
            success, msg = purge_linux_system_deb("smol", escalator="/usr/bin/pkexec")
            self.assertTrue(success)
            self.assertIn("Successfully purged package 'smol'", msg)
            cmd_called = mock_run.call_args[0][0]
            self.assertEqual(cmd_called, ["/usr/bin/pkexec", "apt-get", "purge", "-y", "smol"])

    def test_purge_linux_system_deb_gksudo_fallback_and_dpkg_fallback(self) -> None:
        fail_proc = type(
            "Proc",
            (),
            {"returncode": 100, "stdout": "", "stderr": "Could not get lock /var/lib/dpkg/lock-frontend"},
        )()
        ok_proc = type("Proc", (), {"returncode": 0, "stdout": "dpkg purged", "stderr": ""})()
        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), patch(
            "subprocess.run", side_effect=[fail_proc, ok_proc]
        ) as mock_run:
            success, msg = purge_linux_system_deb("smol", escalator="/usr/bin/gksudo")
            self.assertTrue(success)
            self.assertIn("dpkg -P", msg)
            self.assertEqual(mock_run.call_count, 2)
            first_cmd = mock_run.call_args_list[0][0][0]
            second_cmd = mock_run.call_args_list[1][0][0]
            self.assertEqual(first_cmd, ["/usr/bin/gksudo", "--", "apt-get", "purge", "-y", "smol"])
            self.assertEqual(second_cmd, ["/usr/bin/gksudo", "--", "dpkg", "-P", "smol"])

    def test_purge_linux_system_deb_no_escalator_returns_terminal_command(self) -> None:
        with patch("shutil.which", return_value=None):
            success, msg = purge_linux_system_deb("smol")
            self.assertFalse(success)
            self.assertIn("sudo apt purge -y smol", msg)

    def test_purge_linux_system_deb_cancelled_returns_clear_error(self) -> None:
        cancel_proc = type("Proc", (), {"returncode": 126, "stdout": "", "stderr": "polkit dismissed"})()
        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), patch(
            "subprocess.run", return_value=cancel_proc
        ):
            success, msg = purge_linux_system_deb("smol", escalator="/usr/bin/pkexec")
            self.assertFalse(success)
            self.assertIn("declined or package purge failed", msg)
            self.assertIn("sudo apt purge -y smol", msg)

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

    def test_app_controller_deb_uninstall_flow(self) -> None:
        from smol.app_controller import AppController
        from smol.config.store import ConfigStore
        from smol.utils.uninstaller import UninstallPlan, UninstallResult

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            controller = AppController(self._app, config_store=ConfigStore(config_path=cfg_path))
            self.addCleanup(controller.stop)

            deb_ctx = InstallContext(
                platform="linux",
                is_frozen=True,
                is_source_checkout=False,
                install_dir=Path("/opt/smol"),
                inno_uninstaller=None,
                is_system_deb=True,
            )
            plan = UninstallPlan(
                context=deb_ctx,
                config_dir=Path(tmp),
                config_file=cfg_path,
                lock_file=Path(tmp) / "smol.lock",
            )
            res = UninstallResult(
                removed_paths=["Successfully purged package 'smol' via pkexec."],
                errors=[],
                manual_notes=[],
            )

            with patch("smol.utils.uninstaller.collect_uninstall_targets", return_value=plan), patch(
                "smol.utils.uninstaller.perform_uninstall", return_value=res
            ) as mock_perform, patch(
                "PyQt5.QtWidgets.QMessageBox.information"
            ) as mock_info, patch.object(
                self._app, "quit"
            ) as mock_quit:
                controller.uninstall_application(remove_config=True)
                mock_perform.assert_called_once_with(
                    plan,
                    remove_config=True,
                    remove_registry=True,
                    launch_deferred_cleanup=True,
                )
                mock_info.assert_called_once()
                self.assertIn("successfully uninstalled", mock_info.call_args[0][2])
                mock_quit.assert_called_once()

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
            "assets/icons/smol_app_icon_128.png",
            "assets/icons/smol_app_icon_64.png",
            "assets/icons/smol_app_icon_48.png",
            "assets/icons/smol_app_icon_32.png",
            "assets/icons/smol_app_icon_24.png",
            "assets/icons/smol_app_icon_16.png",
            "assets/icons/smol_tray.png",
            "assets/icons/smol_donut_ring.png",
            "assets/icons/smol.ico",
            "assets/brand/smol_hero_banner.png",
            "assets/social/github_social_preview.png",
        ):
            p = repo_root / png_rel
            self.assertTrue(p.is_file() and p.stat().st_size > 0, f"Missing or empty asset: {p}")

    def test_windows_and_linux_icon_packaging_and_cache_refresh(self) -> None:
        import struct

        repo_root = Path(__file__).resolve().parents[1]

        # 1. Windows .ico contains standard multi-size BMP/DIB frames (16..256)
        ico_bytes = (repo_root / "assets" / "icons" / "smol.ico").read_bytes()
        reserved, ico_type, count = struct.unpack_from("<HHH", ico_bytes, 0)
        self.assertEqual((reserved, ico_type), (0, 1))
        self.assertGreaterEqual(count, 7)
        sizes_found = []
        for idx in range(count):
            w, _h, _c, _r, _p, _bpp, _sz, offset = struct.unpack_from("<BBBBHHII", ico_bytes, 6 + idx * 16)
            sizes_found.append(256 if w == 0 else w)
            # BMP DIB header size is 40
            self.assertEqual(struct.unpack_from("<I", ico_bytes, offset)[0], 40)
        for expected_sz in (16, 24, 32, 48, 64, 128, 256):
            self.assertIn(expected_sz, sizes_found)

        # 2. Inno Setup script installs smol.ico, binds Start Menu/Desktop shortcuts, and refreshes shell cache
        iss_text = (repo_root / "build" / "windows" / "smol_setup.iss").read_text(encoding="utf-8")
        self.assertIn('Source: "..\\..\\assets\\icons\\smol.ico"; DestDir: "{app}"', iss_text)
        self.assertIn('IconFilename: "{app}\\smol.ico"', iss_text)
        self.assertNotIn("{app}\\assets\\icons\\smol.ico", iss_text)
        self.assertIn("SHChangeNotify", iss_text)
        self.assertIn("CurUninstallStepChanged", iss_text)

        # 3. Linux PyInstaller spec, desktop entry, install_user.sh, build_linux.sh, build_appimage.sh
        linux_spec = (repo_root / "build" / "pyinstaller_linux.spec").read_text(encoding="utf-8")
        self.assertIn("smol_app_icon_256.png", linux_spec)

        desktop_text = (repo_root / "build" / "linux" / "smol.desktop").read_text(encoding="utf-8")
        self.assertIn("Icon=smol", desktop_text)
        self.assertIn("StartupWMClass=SMOL", desktop_text)

        install_sh = (repo_root / "build" / "linux" / "install_user.sh").read_text(encoding="utf-8")
        self.assertIn("_internal/assets/icons", install_sh)
        self.assertIn("index.theme", install_sh)
        self.assertIn("$DATA_HOME/pixmaps", install_sh)
        self.assertIn("$PIXMAPS_DIR/smol.png", install_sh)
        self.assertIn("$DATA_HOME/icons/smol.png", install_sh)
        self.assertIn("gtk-update-icon-cache", install_sh)
        self.assertIn("update-desktop-database", install_sh)
        self.assertIn("Icon=$DESKTOP_ICON", install_sh)
        self.assertLess(install_sh.index("gtk-update-icon-cache"), install_sh.index("$APPS_DIR/smol.desktop"))

        uninstall_sh = (repo_root / "build" / "linux" / "uninstall_user.sh").read_text(encoding="utf-8")
        self.assertIn("$DATA_HOME/pixmaps/smol.png", uninstall_sh)
        self.assertIn("gtk-update-icon-cache", uninstall_sh)
        self.assertIn("update-desktop-database", uninstall_sh)

        build_linux_sh = (repo_root / "build" / "scripts" / "build_linux.sh").read_text(encoding="utf-8")
        self.assertIn("pixmaps/smol.png", build_linux_sh)
        self.assertIn("update-icon-caches", build_linux_sh)
        self.assertIn("$STAGE_TAR/icon.png", build_linux_sh)
        self.assertIn("Icon=/usr/share/icons/hicolor/256x256/apps/smol.png", build_linux_sh)
        postinst_block = build_linux_sh.split("DEBIAN/postinst", 1)[1].split("DEBIAN/postrm", 1)[0]
        self.assertLess(postinst_block.index("gtk-update-icon-cache"), postinst_block.index("update-desktop-database"))

        build_appimage_sh = (repo_root / "build" / "scripts" / "build_appimage.sh").read_text(encoding="utf-8")
        self.assertIn("$APPDIR/.DirIcon", build_appimage_sh)
        self.assertIn("index.theme", build_appimage_sh)

        # 4. Flatpak and AUR manifests point to valid icon paths
        flatpak_yaml = (repo_root / "packaging" / "flatpak" / "io.github.ajaycarlos.smol.yaml").read_text(encoding="utf-8")
        self.assertNotIn("src/smol/assets/icons/smol.png", flatpak_yaml)
        self.assertIn("assets/icons/smol_app_icon_256.png", flatpak_yaml)

        pkgbuild_text = (repo_root / "packaging" / "aur" / "PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("Icon=/usr/share/icons/hicolor/256x256/apps/smol.png", pkgbuild_text)

        main_py = (repo_root / "src" / "smol" / "main.py").read_text(encoding="utf-8")
        self.assertIn('setDesktopFileName("smol")', main_py)

    def test_packaging_metadata_owner_website_description_and_version(self) -> None:
        from smol import __version__

        repo_root = Path(__file__).resolve().parents[1]
        self.assertEqual(__version__, "6.0.0")

        build_linux_sh = (repo_root / "build" / "scripts" / "build_linux.sh").read_text(encoding="utf-8")
        self.assertIn("Owner: ajaycarlos <https://buymeacoffee.com/ajaycarlos>", build_linux_sh)
        self.assertIn("https://github.com/ajaycarlos/smol", build_linux_sh)
        self.assertIn("Description: Hold. Drag. Drop. Smol.", build_linux_sh)
        self.assertNotIn("Local-first desktop file compressor", build_linux_sh)
        self.assertNotIn("gmail.com", build_linux_sh)

        build_appimage_sh = (repo_root / "build" / "scripts" / "build_appimage.sh").read_text(encoding="utf-8")
        self.assertIn("<summary>Hold. Drag. Drop. Smol.</summary>", build_appimage_sh)
        self.assertIn("https://github.com/ajaycarlos/smol", build_appimage_sh)

        iss_text = (repo_root / "build" / "windows" / "smol_setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define MyAppVersion "6.0.0"', iss_text)
        self.assertIn("https://buymeacoffee.com/ajaycarlos", iss_text)
        self.assertIn("https://github.com/ajaycarlos/smol", iss_text)
        self.assertIn("Hold. Drag. Drop. Smol.", iss_text)
        self.assertNotIn("gmail.com", iss_text)

        pkgbuild = (repo_root / "packaging" / "aur" / "PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("# Owner: ajaycarlos <https://buymeacoffee.com/ajaycarlos>", pkgbuild)
        self.assertIn("pkgver=6.0.0", pkgbuild)
        self.assertIn("https://github.com/ajaycarlos/smol", pkgbuild)
        self.assertNotIn("gmail.com", pkgbuild)

        pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "6.0.0"', pyproject)
        self.assertIn("https://buymeacoffee.com/ajaycarlos", pyproject)
        self.assertIn("https://github.com/ajaycarlos/smol", pyproject)
        self.assertNotIn("gmail.com", pyproject)

        winget = (repo_root / "packaging" / "winget" / "smol.yaml").read_text(encoding="utf-8")
        self.assertIn("PackageVersion: 6.0.0", winget)
        self.assertIn("https://buymeacoffee.com/ajaycarlos", winget)
        self.assertIn("https://github.com/ajaycarlos/smol", winget)

        scoop = (repo_root / "packaging" / "scoop" / "smol.json").read_text(encoding="utf-8")
        self.assertIn('"version": "6.0.0"', scoop)
        self.assertIn("https://github.com/ajaycarlos/smol", scoop)
        self.assertIn('"32bit"', scoop)
        self.assertIn("SMOL-6.0.0-x86-portable.zip", scoop)

        # Verify x86 (Win7 + Win10 32-bit) build & release configuration
        self.assertIn('#if MyAppArch == "x86"', iss_text)
        self.assertIn("OutputBaseFilename=SMOL-{#MyAppVersion}-x86-Setup", iss_text)
        self.assertIn("0x06030000", iss_text)

        release_yml = (repo_root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("build-windows-x86:", release_yml)
        self.assertIn("architecture: 'x86'", release_yml)
        self.assertIn("build/requirements-win7.txt", release_yml)
        self.assertIn("SMOL-portable-x86.zip", release_yml)
        self.assertIn("innosetup-6.2.2.exe", release_yml)

        build_ps1 = (repo_root / "build" / "scripts" / "build_windows.ps1").read_text(encoding="utf-8")
        self.assertIn("SMOL-$AppVersion-x86-portable.zip", build_ps1)
        self.assertIn("SMOL-$AppVersion-x86-Setup.exe", build_ps1)


if __name__ == "__main__":
    unittest.main()
