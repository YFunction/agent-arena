#!/usr/bin/env python
"""PR 已读检查：远端 head 与 `docs/pr-log.md` 里记的 sha 对比。

为什么要它：同一批 PR 我读过四遍——每次重新拉分支、重新数文件，因为"读过没有"只存在脑子里。
head sha 就是版本戳：相同就不重读，不同只读 `旧sha..新sha` 的增量。

用法（在仓库根目录）：

    python scripts/pr_log.py --check      # 只看要不要重读
    python scripts/pr_log.py --record     # 把远端当前 head 写回 docs/pr-log.md

只读 Git，不改仓库内容（`--record` 只改那张表的两列）。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "docs" / "pr-log.md"
REMOTE = "git@github.com:dkh2007/agent-arena.git"

ROW = re.compile(r"^\|\s*#(\d+)\s*\|[^|]*\|[^|]*\|\s*`([0-9a-f]{7,40})`\s*\|")


def remote_heads() -> dict[str, str]:
    """远端每个 PR 的 head sha。用 git 协议，不需要 API token（GitHub 把 PR 暴露在 refs/pull/）。"""
    out = subprocess.run(
        ["git", "ls-remote", REMOTE, "refs/pull/*/head"],
        cwd=ROOT, capture_output=True, text=True, timeout=90,
    )
    if out.returncode != 0:
        raise SystemExit(f"拉取远端失败：{out.stderr.strip()[:200]}")
    heads: dict[str, str] = {}
    for line in out.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        match = re.search(r"refs/pull/(\d+)/head", ref)
        if match:
            heads[match.group(1)] = sha.strip()
    return heads


def logged() -> dict[str, str]:
    if not LOG.is_file():
        raise SystemExit(f"没有 {LOG.relative_to(ROOT)}——先建表再跑")
    table: dict[str, str] = {}
    for line in LOG.read_text(encoding="utf-8").splitlines():
        match = ROW.match(line)
        if match:
            table[match.group(1)] = match.group(2)
    return table


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PR 已读检查")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="报告哪些要重读")
    group.add_argument("--record", action="store_true", help="把远端当前 head 写回表里")
    args = ap.parse_args(argv)

    heads = remote_heads()
    table = logged()

    if args.record:
        text = LOG.read_text(encoding="utf-8")
        changed = 0
        for number, sha in sorted(heads.items(), key=lambda kv: int(kv[0])):
            if number not in table:
                print(f"  PR #{number} 不在表里（新 PR），需要人工读一遍并加一行")
                continue
            if sha.startswith(table[number]):
                continue
            text = re.sub(
                rf"^(\|\s*#{number}\s*\|[^|]*\|[^|]*\|\s*)`[0-9a-f]{{7,40}}`",
                rf"\g<1>`{sha[:7]}`",
                text, count=1, flags=re.M,
            )
            changed += 1
        LOG.write_text(text, encoding="utf-8")
        print(f"已更新 {changed} 行；表在 {LOG.relative_to(ROOT)}")
        return 0

    fresh, stale, gone = [], [], []
    for number, sha in sorted(heads.items(), key=lambda kv: int(kv[0])):
        if number not in table:
            fresh.append((number, sha))
        # 表里存的是短 sha（7 位），远端给的是完整 40 位 —— 必须按前缀判，
        # 直接相等比较会让"已读"永远判成"有更新"（第一次跑就撞上了）。
        elif sha.startswith(table[number]):
            continue
        else:
            stale.append((number, table[number], sha))
    for number in table:
        if number not in heads:
            gone.append(number)

    if not (fresh or stale or gone):
        print(f"全部已读（{len(table)} 个 PR，head 都没变）——不用再读，直接看 docs/pr-log.md 的结论列")
        return 0

    if stale:
        print("有更新，**只读增量**：")
        for number, old, new in stale:
            print(f"  PR #{number}  {old}..{new}   →  git log --oneline {old}..{new}")
    if fresh:
        print("新 PR，需要整篇读：")
        for number, sha in fresh:
            print(f"  PR #{number}  head={sha[:7]}")
    if gone:
        print(f"远端已没有这些 PR 的引用（可能已关闭/合并）：{', '.join('#' + n for n in gone)}")
    print("\n读完用 --record 把 head 记回表里。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
