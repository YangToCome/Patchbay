# -*- coding: utf-8 -*-
"""
install-skills.py -- 把仓库里的 hcb-communication 技能同步到本机各工具

纯标准库、零依赖、零守护进程：
- 只在对应工具的父配置目录**已经存在**时才写入，绝不在没装该工具的机器上
  建垃圾目录
- 默认直接安装；`--dry-run` 只预览不落盘；`--json` 输出机器可读结果
- 只复制 skill/SKILL.md 一份，内容与仓库完全一致（逐字节相同）

用法：
    python scripts/install-skills.py --dry-run
    python scripts/install-skills.py --dry-run --json
    python scripts/install-skills.py
"""
import argparse
import hashlib
import json
import os
import sys

SKILL_NAME = "hcb-communication"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SOURCE = os.path.join(REPO_ROOT, "skill", "SKILL.md")

# (工具名, 技能目录相对路径, 守卫目录相对路径)
# 守卫目录不存在 = 该工具没装 -> 跳过，不建目录
TARGETS = (
    ("agents", (".agents", "skills"), (".agents",)),
    ("codex", (".codex", "skills"), (".codex",)),
    ("claude", (".claude", "skills"), (".claude",)),
    ("workbuddy", (".workbuddy", "skills"), (".workbuddy",)),
    ("workbuddy-ai", (".workbuddy-ai", "skills"), (".workbuddy-ai",)),
    ("dsh", (".dsh", "skills"), (".dsh",)),
    ("zcode", (".zcode", "skills"), (".zcode",)),
    ("minimax", (".minimax", "skills"), (".minimax",)),
    ("opencode", (".config", "opencode", "skills"), (".config", "opencode")),
    ("stepcode", (".stepcode", "agent", "skills"), (".stepcode",)),
    ("pi", (".pi", "agent", "skills"), (".pi",)),
)


def home_dir(override=None):
    """用户主目录：优先显式参数，其次 HOME（存在才用），最后 expanduser。"""
    if override:
        return os.path.abspath(override)
    env_home = os.environ.get("HOME")
    if env_home and os.path.isdir(env_home):
        return os.path.abspath(env_home)
    return os.path.expanduser("~")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def read_source(path):
    with open(path, "rb") as fh:
        return fh.read()


def write_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def plan(home, source_bytes, dry_run=True):
    """算出每个工具的目标与状态（不落盘）。"""
    results = []
    for tool, skill_rel, guard_rel in TARGETS:
        guard = os.path.join(home, *guard_rel)
        target = os.path.join(home, *skill_rel, SKILL_NAME, "SKILL.md")
        entry = {"tool": tool, "path": target,
                 "sha256": sha256_bytes(source_bytes)}
        if not os.path.isdir(guard):
            entry.update({"state": "skipped", "reason": "parent-missing"})
            results.append(entry)
            continue
        current = None
        if os.path.isfile(target):
            try:
                with open(target, "rb") as fh:
                    current = fh.read()
            except OSError:
                current = None
        if current == source_bytes:
            entry.update({"state": "up-to-date", "reason": None})
        elif dry_run:
            entry.update({"state": "would-write",
                          "reason": "missing" if current is None
                          else "stale"})
        else:
            write_atomic(target, source_bytes)
            entry.update({"state": "written",
                          "reason": "missing" if current is None
                          else "stale"})
        results.append(entry)
    return results


def main():
    ap = argparse.ArgumentParser(
        prog="install-skills.py",
        description="把 hcb-communication 技能同步到本机已安装的工具")
    ap.add_argument("--dry-run", action="store_true",
                    help="只预览要写什么，不落盘")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果")
    ap.add_argument("--home", default=None,
                    help="覆盖技能安装根目录（默认取用户主目录）")
    ap.add_argument("--source", default=DEFAULT_SOURCE,
                    help="技能源文件（默认 skill/SKILL.md）")
    args = ap.parse_args()

    try:
        source_bytes = read_source(args.source)
    except OSError as exc:
        payload = {"ok": False, "action": "install-skills",
                   "status": "failed",
                   "detail": {"reason": "source_unreadable",
                              "error": str(exc)}}
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    home = home_dir(args.home)
    targets = plan(home, source_bytes, dry_run=args.dry_run)
    counts = {"written": 0, "skipped": 0, "up-to-date": 0, "would-write": 0}
    for entry in targets:
        counts[entry["state"]] = counts.get(entry["state"], 0) + 1
    status = "dry-run" if args.dry_run else "installed"
    payload = {"ok": True, "action": "install-skills", "status": status,
               "source": os.path.abspath(args.source),
               "sha256": sha256_bytes(source_bytes),
               "targets": targets,
               "written": counts.get("written", 0),
               "skipped": counts.get("skipped", 0),
               "upToDate": counts.get("up-to-date", 0)}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0

    print("source : %s" % payload["source"])
    print("sha256 : %s" % payload["sha256"])
    for entry in targets:
        note = "" if not entry.get("reason") else "  (%s)" % entry["reason"]
        print("%-13s %-14s %s%s" % (entry["tool"], entry["state"],
                                    entry["path"], note))
    print("written=%d skipped=%d up-to-date=%d"
          % (payload["written"], payload["skipped"], payload["upToDate"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
