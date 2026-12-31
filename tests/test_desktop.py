"""Contract tests for the optional Tauri v2 (Rust) desktop shell.

The Python CLI must stay zero-dependency; these tests only inspect the
`desktop/` scaffold, manifest, config, sources and assets as plain files.
Rust unit tests live in `desktop/src-tauri/src/lib.rs` and run via `cargo test`.
"""

import json
import re
import struct
import unittest
from pathlib import Path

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
                "src-tauri/icons/icon.png",
                "src-tauri/icons/icon.ico"):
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
                "child.kill()", "child.wait()"):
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

    def test_icons_are_valid_minimal_assets(self):
        png = (SRC_TAURI / "icons" / "icon.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", png[16:24])
        self.assertEqual((width, height), (32, 32))
        ico = (SRC_TAURI / "icons" / "icon.ico").read_bytes()
        self.assertEqual(ico[:4], b"\x00\x00\x01\x00")
        count = struct.unpack("<H", ico[4:6])[0]
        self.assertGreaterEqual(count, 1)
        _, _, _, _, _, _, size, offset = struct.unpack("<BBBBHHII",
                                                        ico[6:22])
        self.assertGreater(size, 0)
        self.assertEqual(ico[offset:offset + 8], b"\x89PNG\r\n\x1a\n")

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


if __name__ == "__main__":
    unittest.main()
