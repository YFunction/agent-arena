"""护栏：`review_items.status = 'skipped'` 在语义定下来之前不许被写（B-70）。

`sort_queue()` 只保留 `status == "pending"`，所以写成 `skipped` 的复习项**从此不再出现在
任何队列里**，也没有任何代码能把它改回来——那不是「跳过」，是**静默删除**。它恰好是
参考项目那个 bug 的形状：一次判断被持久化，之后没人再看见它（那边有 30 天 TTL，
这边连 TTL 都没有）。

这一条不禁止将来实现「跳过」，只要求实现时**连解套路径一起想清楚**：
是推迟（改 `due`、状态仍 `pending`）还是永久排除（必须有收回入口）。改这条测试的人，
请先在 `docs/data-model.md` §5.5 的表格里给出那一行的「怎么解套」。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SRC = ROOT / "src" / "arena"

# 只抓「针对 review_items 的 UPDATE 语句里出现 skipped」这一种形状。
# 不做 SQL 解析：这里是护栏，宁可漏判也不许误判——误判会逼人删掉护栏本身。
_UPDATE = re.compile(r"UPDATE\s+review_items\b[\s\S]{0,300}", re.I)
_SKIPPED = re.compile(r"[\"']skipped[\"']")


def scan_for_skipped_writers(source_root: Path = SRC) -> list[tuple[str, str]]:
    """返回 [(文件名, 命中的语句片段)]。空列表 = 没人写 skipped。"""
    hits: list[tuple[str, str]] = []
    for path in sorted(source_root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for m in _UPDATE.finditer(text):
            snippet = m.group(0)
            if _SKIPPED.search(snippet):
                hits.append((path.name, snippet.splitlines()[0].strip()))
    return hits


def test_nothing_writes_the_skipped_status_yet():
    hits = scan_for_skipped_writers()
    assert not hits, (
        "有代码把 review_items 写成 skipped：\n"
        + "\n".join(f"  {name}: {line}" for name, line in hits)
        + "\n`sort_queue()` 只读 pending，写 skipped 等于让这条复习项永久消失。"
        "\n先定解套语义（推迟 vs 永久排除）并写进 docs/data-model.md §5.5 的表，再放开这条。"
    )


def test_the_scan_itself_catches_a_writer(tmp_path):
    """自检：喂一段已知会写 skipped 的代码必须报出来。

    没有这条，扫描逻辑写坏（正则变了、路径错了）时它会一直绿——护栏失效比没有护栏更坏。
    """
    (tmp_path / "fake_store.py").write_text(
        "def f(conn):\n"
        "    conn.execute(\"UPDATE review_items SET status = 'skipped' WHERE review_id = ?\", (1,))\n",
        encoding="utf-8",
    )
    hits = scan_for_skipped_writers(tmp_path)
    assert hits and hits[0][0] == "fake_store.py"

    # 反面：写 done 的不许被误判——否则护栏会逼人删掉它
    (tmp_path / "fake_store.py").write_text(
        "def f(conn):\n"
        "    conn.execute(\"UPDATE review_items SET status = 'done' WHERE review_id = ?\", (1,))\n",
        encoding="utf-8",
    )
    assert scan_for_skipped_writers(tmp_path) == []
