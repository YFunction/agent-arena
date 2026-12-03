"""「跳过一次」= 推迟 due，状态不动（B-71 方案 A）。

外评 2026-12-02 的结构性理由：`review_id` 由 (user, skill, due) 派生，新 due 必然派生新行，
所以「永久排除」在 status 这一层**做不到它承诺的事**——技能明天照样以新行回来，
被永久排除的只是那一行。于是选 A：只挪 due，不动状态机，也不必给"行级墓碑"配收回入口。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import scheduler, store  # noqa: E402

DUE = "2026-12-02T00:00:00+00:00"
AT = "2026-12-02T20:00:00+00:00"
NEXT_DAY = "2026-12-03T00:00:00+00:00"


@pytest.fixture()
def live():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    store.init_db(conn)
    store.migrate(conn)
    store.ensure_user(conn, "u-1")
    for sid in ("sk-1", "sk-2"):
        conn.execute(
            "INSERT INTO skills (skill_id, name, prerequisites, created_at) VALUES (?, ?, ?, ?)",
            (sid, sid, "[]", "2026-12-01T00:00:00+00:00"),
        )
    yield conn
    conn.close()


def _seed(conn, *, skill: str = "sk-1", due: str = DUE, user: str = "u-1",
          status: str = "pending") -> str:
    rid = scheduler.review_id_for(user, skill, due)
    store.save_review_items(conn, [scheduler.ReviewDraft(
        review_id=rid, user_id=user, skill_id=skill, kind="replay",
        source_submission_id="sub-x", due=due, status=status,
    )])
    return rid


def _queue(conn, at: str = AT) -> list[str]:
    return [r["review_id"] for r in scheduler.sort_queue(store.list_review_items(conn, "u-1"), at=at)]


def test_postpone_moves_the_due_and_keeps_it_pending(live):
    """跳过后今天队列里没有它、明天有它，状态仍是 pending——**不是删除**。"""
    rid = _seed(live)
    assert _queue(live) == [rid], "前提：这条今天到期、在队列里"

    new_due = store.postpone_review(live, "u-1", rid, at=AT)

    assert new_due == NEXT_DAY
    row = live.execute("SELECT due, status FROM review_items WHERE review_id = ?", (rid,)).fetchone()
    assert row["due"] == NEXT_DAY and row["status"] == "pending"
    assert _queue(live) == [], "推走之后今天不该再出现"
    assert _queue(live, at="2026-12-03T09:00:00+00:00") == [rid], "明天必须回来"


def test_postponing_twice_stacks(live):
    """连跳两次 = 推两天。每次都是独立动作，不合并、不记忆。"""
    rid = _seed(live)
    store.postpone_review(live, "u-1", rid, at=AT)
    again = store.postpone_review(live, "u-1", rid, at=NEXT_DAY)
    assert again == "2026-12-04T00:00:00+00:00"


def test_a_future_item_cannot_be_postponed(live):
    """还没到期的不能跳——他根本看不见它，谈不上"今天不想做"。"""
    rid = _seed(live, due="2026-12-05T00:00:00+00:00")
    assert store.postpone_review(live, "u-1", rid, at=AT) is None
    row = live.execute("SELECT due FROM review_items WHERE review_id = ?", (rid,)).fetchone()
    assert row["due"] == "2026-12-05T00:00:00+00:00", "一个字都不许动"


def test_only_the_owner_and_only_pending(live):
    """别人的项、已完成的项，都是 None（幂等且不泄露存在性）。"""
    rid = _seed(live)
    assert store.postpone_review(live, "u-other", rid, at=AT) is None
    live.execute("UPDATE review_items SET status = 'done' WHERE review_id = ?", (rid,))
    assert store.postpone_review(live, "u-1", rid, at=AT) is None
    assert store.postpone_review(live, "u-1", "no-such-id", at=AT) is None


@pytest.mark.parametrize("bad", [0, -1, 1.5, "1", True, None])
def test_days_must_be_a_positive_int(live, bad):
    """负数刻意不开放：那会让「跳过」和「拉回」共用一条路径，以后分不清谁改的。"""
    rid = _seed(live)
    with pytest.raises(store.StoreError):
        store.postpone_review(live, "u-1", rid, at=AT, days=bad)
