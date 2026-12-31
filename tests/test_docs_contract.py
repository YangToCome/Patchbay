# -*- coding: utf-8 -*-
"""Documentation contracts: CONTRIBUTING, README accuracy, skill drift.

Covers branch ``docs/contracts-and-contributing``. These are checks the
maintainer would otherwise do by hand against the v1.4 git spec (§10, §13).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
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


def h2_titles(text):
    return re.findall(r"(?m)^## +(.+?)\s*$", text)


def toc_entries(text, toc_title):
    start = text.index("## " + toc_title)
    nxt = text.find("\n## ", start + 1)
    block = text[start:] if nxt < 0 else text[start:nxt]
    return re.findall(r"^- \[([^\]]+)\]\(#([^)]+)\)\s*$", block, re.M)


def github_anchor(title):
    anchor = re.sub(r"[^\w\s-]", "", title.strip().lower())
    return re.sub(r"\s+", "-", anchor)


def sections_by_h2(text):
    parts = re.split(r"(?m)^## ", text)
    result = []
    for part in parts[1:]:
        title, _, body = part.partition("\n")
        result.append((title.strip(), body))
    return result


def table_count(body):
    sep = re.compile(r"^\|\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$")
    return sum(1 for line in body.splitlines() if sep.match(line))


EXPECTED_H2_EN = [
    "Overview", "Main features", "Current version", "Requirements",
    "Install and run", "Usage", "How it works", "Design rules",
    "Configuration", "Project structure", "Dependencies and development",
    "Core terms", "Supported harnesses and platforms",
    "Versioning and compatibility", "Contributing", "Security",
    "Role prompts", "Credits", "License", "More resources",
]
EXPECTED_H2_ZH = [
    "项目简介", "主要功能", "当前版本", "运行环境", "安装与运行", "使用说明",
    "怎么工作", "设计原则", "配置", "项目结构", "依赖与开发", "核心术语",
    "支持的应用与平台", "版本与兼容性", "贡献指南", "安全", "角色提示词",
    "致谢", "许可", "更多资料",
]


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


class ReadmeSpecTests(unittest.TestCase):
    """Spec v1.4 §10.2-§10.5 structure contracts for the bilingual READMEs."""

    def test_toc_matches_headings_and_anchors(self):
        for rel, toc_title in (("README.md", "Table of contents"),
                               ("README.zh-CN.md", "目录")):
            text = read(rel)
            headings = [h for h in h2_titles(text) if h != toc_title]
            entries = toc_entries(text, toc_title)
            self.assertEqual(len(entries), len(headings), rel)
            for (label, anchor), heading in zip(entries, headings):
                self.assertEqual(label, heading, rel)
                self.assertEqual(anchor, github_anchor(heading),
                                 "%s: bad anchor for %s" % (rel, heading))

    def test_spec_section_order_en_and_zh(self):
        en = [h for h in h2_titles(read("README.md"))
              if h != "Table of contents"]
        zh = [h for h in h2_titles(read("README.zh-CN.md")) if h != "目录"]
        self.assertEqual(en, EXPECTED_H2_EN)
        self.assertEqual(zh, EXPECTED_H2_ZH)

    def test_bilingual_readmes_align_sections_tables_and_fences(self):
        en = sections_by_h2(read("README.md"))
        zh = sections_by_h2(read("README.zh-CN.md"))
        self.assertEqual(len(en), len(zh))
        for (et, eb), (zt, zb) in zip(en, zh):
            self.assertEqual(table_count(eb), table_count(zb),
                             "%s / %s table count differs" % (et, zt))
            self.assertEqual(eb.count("```"), zb.count("```"),
                             "%s / %s code fences differ" % (et, zt))

    def test_json_field_schema_table_is_documented(self):
        en = section(read("README.md"), "## Usage", "## How it works")
        zh = section(read("README.zh-CN.md"), "## 使用说明", "## 怎么工作")
        self.assertIn("| Field | Where it appears | Meaning |", en)
        self.assertIn("| 字段 | 出现场景 | 说明 |", zh)
        tokens = ("`ok`", "`action`", "`status`", "`channel`", "`target`",
                  "`detail`", "`detail.reason`", "`detail.delivery`",
                  "`self`", "`acc.openSessions`")
        for token in tokens:
            self.assertIn(token, en, "README.md schema missing %s" % token)
            self.assertIn(token, zh, "README.zh-CN.md schema missing %s" % token)

    def test_usage_documents_self_envelope_and_stdin_examples(self):
        en = section(read("README.md"), "## Usage", "## How it works")
        zh = section(read("README.zh-CN.md"), "## 使用说明", "## 怎么工作")
        for block in (en, zh):
            for token in ("hcb list --self", "--from", "--raw", "--stdin",
                          "--message-file"):
                self.assertIn(token, block)

    def test_overview_states_claude_resume_symmetry(self):
        en = section(read("README.md"), "## Overview", "## Main features")
        zh = section(read("README.zh-CN.md"), "## 项目简介", "## 主要功能")
        self.assertIn("unloaded Claude", en)
        self.assertIn("已卸载", zh)
        for block in (en, zh):
            self.assertIn("--resume", block)

    def test_install_section_documents_upgrade_path(self):
        hcb = support.load("hcb")
        tag = "v%s" % hcb.__version__
        en = section(read("README.md"), "## Install and run", "## Usage")
        zh = section(read("README.zh-CN.md"), "## 安装与运行", "## 使用说明")
        for block in (en, zh):
            self.assertIn("git fetch --tags", block)
            self.assertIn("git checkout %s" % tag, block)
            self.assertIn("git pull", block)

    def test_supported_platforms_table_is_documented(self):
        en = section(read("README.md"), "## Supported harnesses and platforms",
                     "## Versioning and compatibility")
        zh = section(read("README.zh-CN.md"), "## 支持的应用与平台",
                     "## 版本与兼容性")
        self.assertIn("| Platform | Use | Channel | Role | Support level | "
                      "Tested prerequisites |", en)
        self.assertIn("| 平台 | 用途 | 接入通道 | 角色 | 当前支持级别 | "
                      "实测前置条件 |", zh)
        for token in ("Antigravity", "Codex", "Claude Desktop", "ACC",
                      "WorkBuddy", "DSH", "ZCode", "OpenCode", "StepCode",
                      "PI-Desktop", "MiniMax"):
            self.assertIn(token, en, "README.md platforms missing %s" % token)
            self.assertIn(token, zh, "README.zh-CN.md platforms missing %s" % token)


class ReadmeRoomBusTests(unittest.TestCase):
    """Five-verb CLI, room bus JSON contract and the ten-tool matrix."""

    def test_readmes_document_the_five_verbs(self):
        for rel in ("README.md", "README.zh-CN.md"):
            text = read(rel)
            for token in ("`hcb list`", "`hcb send`", "`hcb inbox`",
                          "`hcb reply`", "`hcb room`"):
                self.assertIn(token, text, "%s missing %s" % (rel, token))

    def test_readmes_document_the_room_json_contract(self):
        en = section(read("README.md"), "## Usage", "## How it works")
        zh = section(read("README.zh-CN.md"), "## 使用说明", "## 怎么工作")
        for token in ("`deliveries`", "`seq`", "`eventId`", "`hop`",
                      "`callerChain`", "`idempotencyKey`"):
            self.assertIn(token, en, "README.md missing %s" % token)
            self.assertIn(token, zh, "README.zh-CN.md missing %s" % token)

    def test_readmes_document_the_room_subcommands(self):
        en = section(read("README.md"), "## Usage", "## How it works")
        zh = section(read("README.zh-CN.md"), "## 使用说明", "## 怎么工作")
        for token in ("create", "join", "leave", "history"):
            self.assertIn(token, en, "README.md missing room %s" % token)
            self.assertIn(token, zh, "README.zh-CN.md missing room %s" % token)

    def test_current_version_stays_the_released_tag(self):
        hcb = support.load("hcb")
        tag = "v%s" % hcb.__version__
        for rel in ("README.md", "README.zh-CN.md"):
            text = read(rel)
            self.assertIn(tag, text, rel)

    def test_changelog_records_the_current_release_capabilities(self):
        hcb = support.load("hcb")
        text = read("CHANGELOG.md")
        release_headings = ("## Unreleased", "## v%s" % hcb.__version__,
                            "## [%s]" % hcb.__version__)
        self.assertTrue(any(item in text for item in release_headings),
                        "CHANGELOG.md has none of %s" % (release_headings,))
        for token in ("hcb room", "WorkBuddy", "OpenCode", "StepCode",
                      "PI-Desktop", "MiniMax"):
            self.assertIn(token, text, "CHANGELOG.md missing %s" % token)


class InstallSkillsTests(unittest.TestCase):
    """scripts/install-skills.py only touches tools that are installed."""

    def _run(self, home, *args):
        env = dict(os.environ)
        env["HOME"] = home
        env["USERPROFILE"] = home
        proc = subprocess.run(
            [sys.executable, os.path.join("scripts", "install-skills.py"),
             "--json"] + list(args), cwd=ROOT, capture_output=True, env=env)
        self.assertEqual(proc.returncode, 0,
                         proc.stderr.decode("utf-8", errors="replace"))
        return json.loads(proc.stdout.decode("utf-8"))

    def test_dry_run_only_targets_installed_tools(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".workbuddy"))
            os.makedirs(os.path.join(home, ".minimax"))
            payload = self._run(home, "--dry-run")
            targets = {t["tool"]: t for t in payload["targets"]}
            self.assertEqual(targets["workbuddy"]["state"], "would-write")
            self.assertEqual(targets["minimax"]["state"], "would-write")
            self.assertEqual(targets["zcode"]["state"], "skipped")
            self.assertEqual(targets["zcode"]["reason"], "parent-missing")
            self.assertEqual(payload["sha256"],
                             targets["workbuddy"]["sha256"])
            # dry-run 绝不落盘
            self.assertFalse(os.path.exists(
                os.path.join(home, ".workbuddy", "skills")))

    def test_codex_and_claude_targets_follow_the_guard_rule(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".codex"))
            payload = self._run(home, "--dry-run")
            targets = {t["tool"]: t for t in payload["targets"]}
            self.assertEqual(targets["codex"]["state"], "would-write")
            self.assertEqual(targets["claude"]["state"], "skipped")
            self.assertEqual(targets["claude"]["reason"], "parent-missing")
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".claude"))
            self._run(home)
            self.assertTrue(os.path.isfile(os.path.join(
                home, ".claude", "skills", "hcb-communication", "SKILL.md")))
            self.assertFalse(os.path.exists(os.path.join(home, ".codex")))

    def test_install_writes_identical_content(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".workbuddy"))
            self._run(home)
            path = os.path.join(home, ".workbuddy", "skills",
                                "hcb-communication", "SKILL.md")
            self.assertTrue(os.path.isfile(path))
            with open(path, encoding="utf-8") as fh:
                written = fh.read()
            with open(os.path.join(ROOT, "skill", "SKILL.md"),
                      encoding="utf-8") as fh:
                self.assertEqual(written, fh.read())
            # 未安装的工具不产生垃圾目录
            self.assertFalse(os.path.exists(os.path.join(home, ".zcode")))
            self.assertFalse(os.path.exists(os.path.join(home, ".stepcode")))


class JournalAndSkillTests(unittest.TestCase):
    def test_claude_inbound_guidance_distinguishes_terminal_and_desktop(self):
        files = ("README.md", "README.zh-CN.md", "skill/SKILL.md",
                 "skill/SKILL.min.md", "skill/SKILL.full.md")
        for rel in files:
            with self.subTest(file=rel):
                text = " ".join(read(rel).replace("`", "").split())
                self.assertNotRegex(text, r"(?i)approv(?:e|al) (?:in|on) (?:the )?"
                                    r"Claude Desktop|在\s*(?:Claude Desktop\s*)?"
                                    r"(?:界面|UI)?\s*批准")
                for token in ("claude_desktop_inbound_held_unsupported", "Auto",
                              "crossSessionInbound", "held_for_approval",
                              "held_by_policy", "~/.claude/settings.json"):
                    self.assertIn(token, text, "%s missing %s" % (rel, token))

    def test_journal_documents_round_eleven(self):
        text = read("docs/JOURNAL.md")
        self.assertIn("第十一轮", text)
        for token in ("peer_inbound_gate", "session_meta", "live_hub",
                      "hcb list --self", "--message-file", "v0.1.1"):
            self.assertIn(token, text, "docs/JOURNAL.md missing %s" % token)

    def test_journal_documents_round_twelve(self):
        text = read("docs/JOURNAL.md")
        self.assertIn("第十二轮", text)
        for token in ("hcb room", "callerChain", "maxHops", "WorkBuddy",
                      "OpenCode", "StepCode"):
            self.assertIn(token, text, "docs/JOURNAL.md missing %s" % token)

    def test_skill_full_points_to_existing_readme_section(self):
        text = read("skill/SKILL.full.md")
        self.assertNotIn('README"按需组件"', text)
        self.assertIn("更多资料", text)


class SkillRoomTests(unittest.TestCase):
    """The skill cards must teach the room bus and the ten platforms."""

    FILES = ("skill/SKILL.md", "skill/SKILL.min.md", "skill/SKILL.full.md")

    def test_skill_docs_mention_the_room_bus(self):
        for rel in self.FILES:
            text = read(rel)
            self.assertIn("hcb room", text, rel)

    def test_skill_full_lists_the_ten_platforms(self):
        full = read("skill/SKILL.full.md")
        for token in ("Antigravity", "Codex", "Claude", "WorkBuddy", "DSH",
                      "ZCode", "OpenCode", "StepCode", "PI-Desktop",
                      "MiniMax"):
            self.assertIn(token, full, "skill/SKILL.full.md missing %s" % token)

    def test_skill_docs_mention_the_pull_only_harnesses(self):
        for rel in ("skill/SKILL.md", "skill/SKILL.min.md"):
            text = read(rel)
            self.assertIn("pull_only", text, rel)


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
                     ["inbox", "--help"], ["reply", "--help"],
                     ["room", "--help"], ["room", "create", "--help"],
                     ["room", "send", "--help"], ["room", "inbox", "--help"],
                     ["room", "history", "--help"], ["group", "--help"]):
            proc = subprocess.run([sys.executable, "hcb.py"] + args + [],
                                  cwd=ROOT, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(
                "utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main()
