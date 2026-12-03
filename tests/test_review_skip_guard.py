"""护栏：`review_items.status = 'skipped'` 在语义定下来之前不许被写（B-70 / B-71）。

`sort_queue()` 只保留 `status == "pending"`，所以写成 `skipped` 的复习项**从此不再出现在
任何队列里**，也没有任何代码能把它改回来——那不是「跳过」，是**静默删除**。它恰好是
参考项目那个 bug 的形状：一次判断被持久化，之后没人再看见它（那边有 30 天 TTL，
这边连 TTL 都没有）。

**两层防线，因为一层不够**（外评 2026-12-02 核出）：
1. 运行时守卫在 `store.save_review_items` 里——`status` 是**参数**不是 SQL 字面量，
   `ReviewDraft(status="skipped")` 能一路落库而文本扫描一无所知（实测 added=1）；
2. 文本扫描盯"有人绕过 store 直接拼 SQL"（字面量写法）。

放开协议（改这条测试的人先做这三件事）：① 在 `docs/data-model.md` **§5.8** 第 1 行填上
「怎么解套」；② 补一条恢复路径的测试（skipped 行能被收回或回到队列）；③ 再放开。
"""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import scheduler, store  # noqa: E402

SRC = ROOT / "src" / "arena"

# 只抓「把 'skipped' 当 SQL 字面量写死」这一种形状。**它抓不到参数化写法**——
# `save_review_items` 的 status 走的是 `?` 占位符，`ReviewDraft(status="skipped")`
# 一路落库时源码里连 "skipped" 三个字都不出现。那条路径由运行时守卫负责（见下面第三条测试）。
# 不做 SQL 解析：宁可漏判也不许误判——误判会逼人删掉护栏本身。
_UPDATE = re.compile(r"(?:UPDATE|INSERT\s+INTO)\s+review_items\b[\s\S]{0,300}", re.I)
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
        "\n先定解套语义并写进 docs/data-model.md §5.8（持久的否定结论）第 1 行，再放开这条。"
        "\n「跳过一次」已经有出口：store.postpone_review()（due 后移，状态仍 pending）。"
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


# ── 运行时守卫：INSERT 路径（参数化，文本扫描看不见）────────────────────────


@pytest.fixture()
def live():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    store.init_db(conn)
    store.migrate(conn)
    store.ensure_user(conn, "u-guard")
    conn.execute(
        "INSERT INTO skills (skill_id, name, prerequisites, created_at) VALUES (?, ?, ?, ?)",
        ("sk-guard", "guard", "[]", "2026-12-02T00:00:00+00:00"),
    )
    yield conn
    conn.close()


def _draft(status: str, due: str = "2026-12-02T00:00:00+00:00") -> "scheduler.ReviewDraft":
    return scheduler.ReviewDraft(
        review_id=scheduler.review_id_for("u-guard", "sk-guard", due),
        user_id="u-guard", skill_id="sk-guard", kind="replay",
        source_submission_id="sub-guard", due=due, status=status,
    )


def test_insert_with_skipped_is_refused(live):
    """`ReviewDraft(status="skipped")` 必须落不了库（外评 2026-12-02 实测过的盲区）。

    改前：`save_review_items` 原样把 status 写进去，`added=1`，这条复习项随后从
    `sort_queue` 消失且救不回来。文本扫描看不见它，因为值是参数、不是 SQL 字面量。
    """
    with pytest.raises(store.StoreError) as exc:
        store.save_review_items(live, [_draft("skipped")])
    assert "postpone_review" in str(exc.value), "报错要指向正确出口，不能只说「不行」"
    assert live.execute("SELECT COUNT(*) FROM review_items").fetchone()[0] == 0, "半条也不能留"


def test_pending_still_saves_normally(live):
    """反面：守卫不许误伤正常写入——否则它会被绕过或删掉。"""
    assert store.save_review_items(live, [_draft("pending")]) == (1, 0)
    assert live.execute("SELECT status FROM review_items").fetchone()["status"] == "pending"
