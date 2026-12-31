"""Contract tests for the optional Tauri v2 (Rust) desktop shell.

The Python CLI must stay zero-dependency; these tests only inspect the
`desktop/` scaffold, manifest, config, sources and assets as plain files.
Rust unit tests live in `desktop/src-tauri/src/lib.rs` and run via `cargo test`.
"""

import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "desktop"
SRC_TAURI = DESKTOP / "src-tauri"


def _read(path):
    return Path(path).read_text(encoding="utf-8")


def _hcb_version():
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']',
                      _read(ROOT / "hcb.py"), re.M)
    return match.group(1) if match else ""


class DesktopScaffoldTests(unittest.TestCase):
    def test_desktop_scaffold_files_exist(self):
        for rel in (
                "package.json",
                "dist/index.html",
                "src-tauri/Cargo.toml",
                "src-tauri/build.rs",
                "src-tauri/tauri.conf.json",
                "src-tauri/src/main.rs",
                "src-tauri/src/lib.rs",
                "src-tauri/capabilities/default.json",
                "scripts/gen-icons.py",
                "src-tauri/icons/icon.png",
                "src-tauri/icons/icon.ico",
                "src-tauri/icons/32x32.png",
                "src-tauri/icons/128x128.png",
                "src-tauri/icons/128x128@2x.png",
                "src-tauri/icons/nsis-sidebar.bmp",
                "src-tauri/icons/nsis-header.bmp"):
            self.assertTrue((DESKTOP / rel).is_file(),
                            "missing desktop/%s" % rel)

    def test_versions_track_hcb_version(self):
        version = _hcb_version()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        cargo = _read(SRC_TAURI / "Cargo.toml")
        self.assertRegex(cargo, r'(?m)^version\s*=\s*"%s"'
                         % re.escape(version))
        pkg = json.loads(_read(DESKTOP / "package.json"))
        self.assertEqual(pkg["version"], version)
        conf = json.loads(_read(SRC_TAURI / "tauri.conf.json"))
        self.assertEqual(conf["version"], version)

    def test_cargo_manifest_declares_tauri_v2_and_tray(self):
        cargo = _read(SRC_TAURI / "Cargo.toml")
        self.assertIn('name = "patchbay-desktop"', cargo)
        self.assertRegex(cargo, r'(?m)^tauri\s*=\s*\{[^}]*version\s*=\s*"2')
        self.assertIn("tray-icon", cargo)
        self.assertIn("image-png", cargo)
        self.assertRegex(cargo,
                         r'(?m)^tauri-build\s*=\s*\{[^}]*version\s*=\s*"2')
        self.assertRegex(cargo, r'(?m)^serde_json\s*=\s*"1')

    def test_tauri_conf_window_shell_identity(self):
        conf = json.loads(_read(SRC_TAURI / "tauri.conf.json"))
        self.assertEqual(conf["productName"], "Patchbay")
        self.assertEqual(conf["identifier"], "com.patchbay.desktop")
        windows = conf["app"]["windows"]
        self.assertEqual(len(windows), 1)
        win = windows[0]
        self.assertEqual(win["label"], "main")
        self.assertEqual(win["title"], "Patchbay — 多智能体协作控制台")
        self.assertEqual((win["width"], win["height"]), (1360, 860))
        self.assertEqual((win["minWidth"], win["minHeight"]), (960, 640))
        self.assertIs(win["center"], True)
        dist = (SRC_TAURI / conf["build"]["frontendDist"]).resolve()
        self.assertTrue((dist / "index.html").is_file(),
                        "frontendDist must contain the splash index.html")
        icons = conf["bundle"]["icon"]
        self.assertIn("icons/icon.png", icons)
        self.assertIn("icons/icon.ico", icons)

    def test_rust_shell_contracts(self):
        lib = _read(SRC_TAURI / "src" / "lib.rs")
        for token in (
                "PATCHBAY_ROOT", "PATCHBAY_PYTHON", "127.0.0.1",
                '"/api/rooms"', '"--host"', '"--port"', '"--no-open"',
                "CREATE_NO_WINDOW", "TrayIconBuilder",
                "显示主窗口", "重新加载", "退出 Patchbay",
                "CloseRequested", "prevent_close", ".hide()",
                "RunEvent::Exit", "navigate", "free_loopback_port",
                "find_repo_root", "server_args", "#[cfg(test)]",
                "child.kill()", "child.wait()", "desktop.json", "repoRoot",
                "HCB_HOME", "read_desktop_repo_root",
                "write_desktop_repo_root", "resolve_repo_root_with",
                "remember_repo_root"):
            self.assertIn(token, lib,
                          "desktop/src-tauri/src/lib.rs missing %s" % token)

    def test_entrypoints_and_package_scripts(self):
        main_rs = _read(SRC_TAURI / "src" / "main.rs")
        self.assertIn("patchbay_desktop_lib::run()", main_rs)
        self.assertIn('windows_subsystem = "windows"', main_rs)
        build_rs = _read(SRC_TAURI / "build.rs")
        self.assertIn("tauri_build::build()", build_rs)
        pkg = json.loads(_read(DESKTOP / "package.json"))
        self.assertEqual(
            pkg["scripts"]["build"],
            "cargo build --release --manifest-path src-tauri/Cargo.toml")
        self.assertEqual(
            pkg["scripts"]["dev"],
            "cargo run --manifest-path src-tauri/Cargo.toml")
        self.assertFalse(pkg.get("dependencies"))
        self.assertFalse(pkg.get("devDependencies"))

    def test_icons_are_branded_multi_size_assets(self):
        png = (SRC_TAURI / "icons" / "icon.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", png[16:24]), (256, 256))
        for name, size in (("32x32.png", 32), ("128x128.png", 128),
                           ("128x128@2x.png", 256)):
            data = (SRC_TAURI / "icons" / name).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", name)
            self.assertEqual(struct.unpack(">II", data[16:24]),
                             (size, size), name)
        ico = (SRC_TAURI / "icons" / "icon.ico").read_bytes()
        self.assertEqual(ico[:4], b"\x00\x00\x01\x00")
        count = struct.unpack("<H", ico[4:6])[0]
        self.assertEqual(count, 6)
        sizes = set()
        for index in range(count):
            entry = ico[6 + index * 16: 22 + index * 16]
            width = entry[0] or 256
            height = entry[1] or 256
            self.assertEqual(width, height)
            size, offset = struct.unpack("<II", entry[8:16])
            self.assertGreater(size, 0)
            self.assertEqual(ico[offset:offset + 8], b"\x89PNG\r\n\x1a\n")
            sizes.add(width)
        self.assertEqual(sizes, {16, 32, 48, 64, 128, 256})

    def test_nsis_installer_branding_config_and_bmps(self):
        conf = json.loads(_read(SRC_TAURI / "tauri.conf.json"))
        nsis = conf["bundle"]["windows"]["nsis"]
        self.assertEqual(nsis["installerIcon"], "icons/icon.ico")
        self.assertEqual(nsis["headerImage"], "icons/nsis-header.bmp")
        self.assertEqual(nsis["sidebarImage"], "icons/nsis-sidebar.bmp")
        self.assertEqual(nsis["languages"], ["SimpChinese", "English"])
        icons = conf["bundle"]["icon"]
        for name in ("icons/icon.png", "icons/icon.ico", "icons/32x32.png",
                     "icons/128x128.png", "icons/128x128@2x.png"):
            self.assertIn(name, icons)
        for name, expected in (("nsis-header.bmp", (150, 57)),
                               ("nsis-sidebar.bmp", (164, 314))):
            data = (SRC_TAURI / "icons" / name).read_bytes()
            self.assertEqual(data[:2], b"BM", name)
            pixel_offset = struct.unpack("<I", data[10:14])[0]
            dib_size = struct.unpack("<I", data[14:18])[0]
            self.assertGreaterEqual(dib_size, 40)
            width, height = struct.unpack("<ii", data[18:26])
            planes, bpp = struct.unpack("<HH", data[26:30])
            self.assertEqual((width, abs(height)), expected, name)
            self.assertEqual((planes, bpp), (1, 24), name)
            row_size = ((width * 3 + 3) // 4) * 4
            self.assertEqual(
                len(data), 14 + dib_size + row_size * abs(height), name)
            pixels = data[pixel_offset:pixel_offset + row_size * abs(height)]
            self.assertGreater(len(set(pixels[:600])), 8,
                               "%s looks blank" % name)

    def test_gen_icons_script_is_stdlib_and_reproducible(self):
        script = DESKTOP / "scripts" / "gen-icons.py"
        source = _read(script)
        for token in ("import struct", "import zlib", "def build_icon",
                      "def encode_ico", "def encode_bmp", "--out"):
            self.assertIn(token, source)
        self.assertNotIn("PIL", source)
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, str(script), "--out", tmp],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            for name in ("icon.ico", "icon.png", "32x32.png", "128x128.png",
                         "128x128@2x.png", "nsis-sidebar.bmp",
                         "nsis-header.bmp"):
                self.assertEqual(
                    (Path(tmp) / name).read_bytes(),
                    (SRC_TAURI / "icons" / name).read_bytes(),
                    "desktop/src-tauri/icons/%s is not reproducible" % name)

    def test_gitignore_excludes_desktop_build_artifacts(self):
        text = _read(ROOT / ".gitignore")
        for token in (
                "desktop/src-tauri/target/",
                "desktop/node_modules/",
                "desktop/src-tauri/gen/"):
            self.assertIn(token, text)

    def test_splash_page_is_self_contained(self):
        html = _read(DESKTOP / "dist" / "index.html")
        self.assertIn("Patchbay", html)
        self.assertIn("正在启动", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script src", html)
        self.assertNotIn("<link ", html)


class DesktopPathDiscoveryTests(unittest.TestCase):
    def test_room_ui_records_repo_root_in_desktop_json(self):
        room_ui = support.load("room_ui")
        self.assertTrue(hasattr(room_ui, "record_desktop_repo_root"))
        with tempfile.TemporaryDirectory() as home:
            config = Path(home) / "desktop.json"
            written = room_ui.record_desktop_repo_root(home=home)
            self.assertEqual(Path(written).resolve(), config.resolve())
            data = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(Path(data["repoRoot"]).resolve(), ROOT.resolve())
            self.assertEqual(set(data), {"repoRoot"})
            config.write_text(json.dumps(
                {"theme": "dark", "repoRoot": "old"}), encoding="utf-8")
            room_ui.record_desktop_repo_root(home=home)
            data2 = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(data2["theme"], "dark")
            self.assertEqual(Path(data2["repoRoot"]).resolve(), ROOT.resolve())
            config.write_text("{not json", encoding="utf-8")
            room_ui.record_desktop_repo_root(home=home)
            data3 = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(Path(data3["repoRoot"]).resolve(), ROOT.resolve())

    def test_room_ui_serve_records_desktop_json_on_startup(self):
        room_ui = support.load("room_ui")

        class FakeServer:
            server_address = ("127.0.0.1", 0)

            def serve_forever(self, poll_interval=0.2):
                return None

            def server_close(self):
                return None

        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"HCB_HOME": home}, clear=False), \
                    mock.patch.object(room_ui, "make_server",
                                      return_value=FakeServer()), \
                    mock.patch.object(room_ui, "prewarm_catalog", lambda: None), \
                    mock.patch("builtins.print"):
                room_ui.serve(room=None, host="127.0.0.1", port=0,
                              open_window=False, once=True)
            config = Path(home) / "desktop.json"
            self.assertTrue(config.is_file())
            data = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(Path(data["repoRoot"]).resolve(), ROOT.resolve())


class CrossPlatformDesktopTests(unittest.TestCase):
    def test_rust_lib_uses_platform_guards_and_posix_python3_fallback(self):
        lib = _read(SRC_TAURI / "src" / "lib.rs")
        self.assertIn("#[cfg(windows)]\nuse std::os::windows::process::CommandExt;", lib)
        self.assertIn("#[cfg(windows)]\nconst CREATE_NO_WINDOW", lib)
        self.assertIn("#[cfg(not(windows))]", lib)
        self.assertIn("python3", lib)
        self.assertIn("USERPROFILE", lib)
        self.assertIn("HOME", lib)
        self.assertIn("pub fn home_dir", lib)
        self.assertIn("pub fn python_binary_candidates", lib)
        self.assertIn("pick_python_from_path", lib)
        # creation_flags must be compiled only inside #[cfg(windows)].
        marker = "command.creation_flags(CREATE_NO_WINDOW);"
        idx = lib.index(marker)
        before = lib[:idx]
        self.assertGreater(before.rfind("#[cfg(windows)]"), before.rfind("#[cfg(not(windows))]"))

    def test_find_app_browser_supports_macos_and_linux(self):
        ui = support.load("room_ui")
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        edge = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
        with mock.patch.dict(os.environ, {"HCB_UI_BROWSER": ""}, clear=False):
            found = ui._find_app_browser(
                platform="darwin", isfile=lambda path: path == chrome,
                which=lambda name: None)
            self.assertEqual(found, chrome)
            found_edge = ui._find_app_browser(
                platform="darwin", isfile=lambda path: path == edge,
                which=lambda name: None)
            self.assertEqual(found_edge, edge)
            found_linux = ui._find_app_browser(
                platform="linux", isfile=lambda path: False,
                which=lambda name: ("/usr/bin/" + name)
                if name in ("google-chrome", "chromium") else None)
            self.assertEqual(found_linux, "/usr/bin/google-chrome")
            found_chromium = ui._find_app_browser(
                platform="linux", isfile=lambda path: False,
                which=lambda name: "/snap/bin/chromium"
                if name == "chromium" else None)
            self.assertEqual(found_chromium, "/snap/bin/chromium")
            found_edge_linux = ui._find_app_browser(
                platform="linux", isfile=lambda path: False,
                which=lambda name: "/usr/bin/microsoft-edge"
                if name == "microsoft-edge" else None)
            self.assertEqual(found_edge_linux, "/usr/bin/microsoft-edge")
            self.assertIsNone(ui._find_app_browser(
                platform="linux", isfile=lambda path: False,
                which=lambda name: None))

    def test_tauri_bundle_targets_cover_three_platforms(self):
        base = json.loads(_read(SRC_TAURI / "tauri.conf.json"))
        self.assertTrue(base["bundle"]["active"])
        self.assertEqual(base["bundle"]["targets"], "all")
        expected = {
            "windows": {"nsis", "msi"},
            "macos": {"dmg", "app"},
            "linux": {"deb", "appimage"},
        }
        for platform, targets in expected.items():
            path = SRC_TAURI / ("tauri.%s.conf.json" % platform)
            self.assertTrue(path.is_file(),
                            "missing platform bundle config: %s" % path.name)
            conf = json.loads(_read(path))
            self.assertEqual(set(conf["bundle"]["targets"]), targets)

    def test_release_workflow_covers_tests_three_platform_builds_and_upload(self):
        path = ROOT / ".github" / "workflows" / "release-desktop.yml"
        self.assertTrue(path.is_file(), "missing GitHub Actions workflow")
        text = _read(path)
        for token in (
                "push:", "tags:", "- \"v*\"", "workflow_dispatch:",
                "permissions:", "contents: write",
                "ubuntu-latest", "macos-latest", "windows-latest",
                "python -m unittest discover -s tests", "cargo test",
                "libwebkit2gtk-4.1-dev", "libayatana-appindicator3-dev",
                "aarch64-apple-darwin", "x86_64-apple-darwin",
                "nsis", "msi", "dmg", "deb", "appimage",
                "tauri-apps/tauri-action@v0", "GITHUB_TOKEN",
                "test:", "build-desktop:"):
            self.assertIn(token, text, "release workflow missing %s" % token)


if __name__ == "__main__":
    unittest.main()
