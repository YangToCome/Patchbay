# -*- coding: utf-8 -*-
"""Runtime version single-source contract (spec v1.4 §2.5, §9.1, §10.3).

In development state (``0.0.0-dev``) only the version source and CLI flags
are enforced. Once ``hcb.__version__`` is a release version, the changelog
and both READMEs must agree with it.
"""
import os
import re
import subprocess
import sys
import unittest

import support

ROOT = support.REPO_ROOT
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")


def read(relpath):
    with open(os.path.join(ROOT, relpath), encoding="utf-8") as fh:
        return fh.read()


def section_at(text, heading):
    start = text.index(heading)
    nxt = text.find("\n## ", start + len(heading))
    return text[start:] if nxt < 0 else text[start:nxt]


class VersionSourceTests(unittest.TestCase):
    def test_module_exposes_semver_version(self):
        hcb = support.load("hcb")
        version = getattr(hcb, "__version__", None)
        self.assertIsInstance(version, str)
        self.assertTrue(version.strip())
        self.assertRegex(version, SEMVER_RE)

    def test_cli_version_flags_match_module(self):
        hcb = support.load("hcb")
        version = hcb.__version__
        for flag in ("--version", "-V"):
            proc = subprocess.run([sys.executable, "hcb.py", flag], cwd=ROOT,
                                  capture_output=True)
            out = proc.stdout.decode("utf-8", errors="replace").strip()
            self.assertEqual(proc.returncode, 0,
                             "%s failed: %s" % (flag, proc.stderr.decode(
                                 "utf-8", errors="replace")))
            self.assertTrue(out.startswith("hcb "), out)
            self.assertIn(version, out)

    def test_help_lists_version_flag(self):
        proc = subprocess.run([sys.executable, "hcb.py", "--help"], cwd=ROOT,
                              capture_output=True)
        out = proc.stdout.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--version", out)

    def test_release_metadata_matches_version_source(self):
        hcb = support.load("hcb")
        version = hcb.__version__
        if version.endswith("-dev"):
            self.skipTest("development version: release docs not required")
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "CHANGELOG.md")),
                        "CHANGELOG.md must exist for a release version")
        changelog = read("CHANGELOG.md")
        headings = ("## [%s]" % version, "## v%s" % version)
        heading = next((item for item in headings if item in changelog), None)
        self.assertIsNotNone(heading,
                             "CHANGELOG.md must contain one of %s" % (headings,))
        self.assertRegex(section_at(changelog, heading), r"\d{4}-\d{2}-\d{2}")
        for rel, heading in (("README.md", "## Current version"),
                             ("README.zh-CN.md", "## 当前版本")):
            text = read(rel)
            self.assertIn(heading, text, "%s missing %s" % (rel, heading))
            block = section_at(text, heading)
            self.assertIn("v%s" % version, block,
                          "%s current-version block must match %s"
                          % (rel, version))
            self.assertIn("CHANGELOG.md", text, rel)


if __name__ == "__main__":
    unittest.main()
