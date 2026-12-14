# -*- coding: utf-8 -*-
"""Documentation contracts: CONTRIBUTING, README accuracy, skill drift.

Covers branch ``docs/contracts-and-contributing``. These are checks the
maintainer would otherwise do by hand against the v1.4 git spec (§10, §13).
"""
import os
import re
import subprocess
import sys
import unittest

import support

ROOT = support.REPO_ROOT

MACHINE_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:\\Users\\(?!<you>|\$|%)[A-Za-z0-9_.-]+"),
    re.compile(r"[A-Za-z]:/Users/(?!<you>|\$|%)[A-Za-z0-9_.-]+"),
    re.compile(r"[A-Za-z]:\\Project[\\/]", re.IGNORECASE),
    re.compile(r"[A-Za-z]:/Project/", re.IGNORECASE),
    re.compile(r"[A-Za-z]:/work/1\.code"),
]


def read(relpath):
    with open(os.path.join(ROOT, relpath), encoding="utf-8") as fh:
        return fh.read()


def section(text, start, end):
    begin = text.index(start)
    finish = text.index(end, begin)
    return text[begin:finish]


def tracked_text_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                         check=True)
    for rel in out.stdout.decode("utf-8").splitlines():
        if not rel.endswith((".md", ".py", ".sh", ".mjs", ".cmd")):
            continue
        yield rel, read(rel)


class ContributingTests(unittest.TestCase):
    def test_contributing_registers_repo_rules(self):
        path = os.path.join(ROOT, "CONTRIBUTING.md")
        self.assertTrue(os.path.isfile(path),
                        "CONTRIBUTING.md must register repo-level rules")
        text = read("CONTRIBUTING.md")
        for token in ("main", "`core`", "`cli`", "`sessions`", "`send`",
                      "`claude`", "`wsl`", "`test`", "`docs`",
                      "python -m unittest discover -s tests -v",
                      "git diff --check", "git merge --no-ff",
                      "merge(<scope>): <branch> → main", "第三方"):
            self.assertIn(token, text)


class ReadmeTests(unittest.TestCase):
    def test_english_readme_uses_real_remote(self):
        text = read("README.md")
        self.assertNotIn("github.com/<you>", text)
        self.assertIn("https://github.com/YangToCome/Patchbay.git", text)

    def test_both_readmes_document_tests_contributing_and_cmd_shim(self):
        for rel in ("README.md", "README.zh-CN.md"):
            text = read(rel)
            for token in ("tests/", "CONTRIBUTING.md", "hcb.cmd",
                          "python -m unittest discover -s tests -v"):
                self.assertIn(token, text, "%s missing %s" % (rel, token))

    def test_architecture_attributes_claude_to_native_claude(self):
        en = section(read("README.md"), "## How it works", "## Design rules")
        self.assertIn("native/native-claude.py", en)
        zh = section(read("README.zh-CN.md"), "## 怎么工作", "## 设计原则")
        self.assertIn("native/native-claude.py", zh)

    def test_json_contract_is_documented(self):
        for rel in ("README.md", "README.zh-CN.md"):
            text = read(rel)
            for token in ("`ok`", "`action`", "`status`", "`channel`"):
                self.assertIn(token, text, "%s missing %s" % (rel, token))


class SkillTests(unittest.TestCase):
    FILES = ("skill/SKILL.min.md", "skill/SKILL.full.md")

    def test_skill_docs_do_not_promote_fast_flag(self):
        for rel in self.FILES:
            self.assertNotIn("--fast", read(rel), rel)

    def test_skill_docs_agree_on_agy_project_limit(self):
        for rel in self.FILES:
            text = read(rel)
            self.assertIn("同项目", text, rel)
            self.assertNotIn("不受此限", text, rel)

    def test_skill_docs_document_json_list_and_claude(self):
        full = read("skill/SKILL.full.md")
        self.assertIn("list --json", full)
        self.assertIn("claude-pipe", full)
        min_card = read("skill/SKILL.min.md")
        self.assertIn("list --json", min_card)
        self.assertIn("claude", min_card.lower())


class MachinePathTests(unittest.TestCase):
    def test_no_machine_specific_paths_in_tracked_text(self):
        problems = []
        for rel, text in tracked_text_files():
            for pattern in MACHINE_PATH_PATTERNS:
                for match in pattern.finditer(text):
                    problems.append("%s: %s" % (rel, match.group(0)))
        self.assertEqual(problems, [])


class HelpSmokeTests(unittest.TestCase):
    def test_every_verb_help_exits_zero(self):
        for args in (["--help"], ["list", "--help"], ["send", "--help"],
                     ["inbox", "--help"], ["reply", "--help"]):
            proc = subprocess.run([sys.executable, "hcb.py"] + args + [],
                                  cwd=ROOT, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(
                "utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main()
