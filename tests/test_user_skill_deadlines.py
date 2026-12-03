"""B-09b ①：「项目截止」数据的家（`user_skill_deadlines`）。

排程的四个因子里，截止一直是**弃权**的那一个——不是不想做，是没地方存。
这一版给它建了表，粒度是「每人每技能」，录入形态是「一次事件 + 勾若干技能」。

这一组测试锁的是四件事，每件都对应一个真实的错法：

1. **一次写多行**：要求逐技能填，结果会是没人填、或只填最急的那一条；
2. **同技能多条取最早**：取均值会造出一个谁也没说过的日期（读侧 `MIN(due)`）；
3. **归一成 UTC 秒级再落库**：`MIN` 比的是字符串，跨偏移时字符串序与时间序相反；
4. **`None` 与 `{}` 必须分开**：`None` = 从库读，`{}` = 明确「这次没有数据」。
   混成一个，接上表之后默认路径就永远读不到库——静默失效里最难查的一种。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import schedule_advisor as adv  # noqa: E402
from arena import scheduler as sch  # noqa: E402
from arena import store  # noqa: E402

USER = "u-ddl"
OTHER = "u-ddl-other"
SK_A, SK_B = "sk-ddl-a", "sk-ddl-b"
AT = "2026-12-03T00:00:00+00:00"


def _add_skill(conn: sqlite3.Connection, skill_id: str) -> None:
    conn.execute(
        "INSERT INTO skills (skill_id, name, prerequisites, created_at) VALUES (?, ?, ?, ?)",
        (skill_id, skill_id, "[]", "2026-12-01T00:00:00+00:00"),
    )


def _add_item(conn: sqlite3.Connection, user_id: str, skill_id: str, due: str) -> str:
    """直接写一条到期的复习项。

    不走 `store.save_review_items`：那条路径要求 `source_submission_id` 指向一份真提交
    （外键，`store.connect` 每个连接都开了 `PRAGMA foreign_keys = ON`），而本组测试关心的是
    「截止怎么进排程」，造一份完整提交只会把测试变慢、变脆。这里写 NULL——这一列本来就允许空
    （历史上手工补的项、以及将来的「临时加练」都没有来源提交）。
    """
    review_id = sch.review_id_for(user_id, skill_id, due)
    conn.execute(
        "INSERT INTO review_items (review_id, user_id, skill_id, kind, task_id, "
        "source_submission_id, due, status, created_at) VALUES (?, ?, ?, 'replay', NULL, "
        "NULL, ?, 'pending', ?)",
        (review_id, user_id, skill_id, due, "2026-12-01T00:00:00+00:00"),
    )
    return review_id


@pytest.fixture()
def db(tmp_path):
    conn = store.connect(tmp_path / "ddl.db")
    store.init_db(conn)
    store.migrate(conn)
    store.ensure_user(conn, USER)
    store.ensure_user(conn, OTHER)
    _add_skill(conn, SK_A)
    _add_skill(conn, SK_B)
    yield conn
    conn.close()


def test_one_event_writes_one_row_per_skill_and_normalises_utc(db):
    """「这周五交」+ 勾两个技能 ⇒ 两行；`+08:00` 的输入必须归一成 UTC 秒级。

    归一不是为了好看：读侧用 `MIN(due)` 取最早，而 `MIN` 比字符串。
    `2026-12-20T08:00:00+08:00` 与 `2026-12-20T02:00:00+00:00` 是同一天的前后关系，
    字符串序却相反——不归一，`MIN` 会挑错那条。
    """
    written = store.set_user_skill_deadlines(
        db, USER, due="2026-12-20T08:00:00+08:00", skill_ids=[SK_A, SK_B],
        source_event="期中项目",
    )
    assert written == 2
    rows = db.execute(
        "SELECT skill_id, due, source_event FROM user_skill_deadlines "
        "WHERE user_id = ? ORDER BY skill_id", (USER,),
    ).fetchall()
    assert [r["skill_id"] for r in rows] == sorted([SK_A, SK_B])
    assert {r["due"] for r in rows} == {"2026-12-20T00:00:00+00:00"}
    assert {r["source_event"] for r in rows} == {"期中项目"}


def test_earliest_deadline_wins_for_the_same_skill(db):
    """两个事件都含同一个技能 ⇒ 读侧取最早那个（最保守，也唯一可解释）。"""
    store.set_user_skill_deadlines(db, USER, due="2026-12-20T00:00:00+00:00",
                                   skill_ids=[SK_A], source_event="期末")
    store.set_user_skill_deadlines(db, USER, due="2026-12-10T00:00:00+00:00",
                                   skill_ids=[SK_A, SK_B], source_event="小测")
    mapping = store.user_skill_deadline_map(db, USER)
    assert mapping[SK_A] == "2026-12-10T00:00:00+00:00"
    assert mapping[SK_B] == "2026-12-10T00:00:00+00:00"


def test_deadlines_are_per_user(db):
    """截止是学习者自己的事实，不是题目的固有属性：换个用户就该看不见。"""
    store.set_user_skill_deadlines(db, USER, due="2026-12-10T00:00:00+00:00", skill_ids=[SK_A])
    assert store.user_skill_deadline_map(db, OTHER) == {}


def test_advise_reads_deadlines_from_the_table(db):
    """不传参也要读得到（B-09b 的完工判据）：`None` 的语义是「从库里读」。"""
    _add_item(db, USER, SK_A, AT)
    at = datetime(2026, 12, 3, tzinfo=timezone.utc)
    store.set_user_skill_deadlines(db, USER, due=at.isoformat(), skill_ids=[SK_A])

    advice = adv.advise_from_store(db, USER, at=AT)
    assert advice.abstained != ("deadline",), "库里有截止，因子不该弃权"
    peak = [j for j in advice.judged if j.skill_id == SK_A][0]
    factor = [f for f in peak.factors if f.name == "deadline"][0]
    assert factor.value == 1.0, "当天截止 ⇒ 压力满格"
    assert factor.imputed is False


def test_explicit_empty_mapping_still_means_no_data(db):
    """`{}` = 明确「这次没有截止数据」，不许被读库的默认值顶掉。

    这条是上一个实现的陷阱：若把 `None` 与 `{}` 都当「没传」，接上表之后默认路径
    永远读库里那份，测试和演示脚本再也没法构造「截止缺失」的场景。
    """
    _add_item(db, USER, SK_A, AT)
    store.set_user_skill_deadlines(db, USER, due="2026-12-03T00:00:00+00:00", skill_ids=[SK_A])

    advice = adv.advise_from_store(db, USER, at=AT, deadlines={})
    assert "deadline" in advice.abstained, "明确传空映射 ⇒ 截止必须弃权，不许悄悄读库"


def test_advise_from_store_is_still_read_only_with_the_new_table(db):
    """排程仍然只读：有了新表之后，取数路径不许顺手写缓存。"""
    _add_item(db, USER, SK_A, AT)
    store.set_user_skill_deadlines(db, USER, due="2026-12-05T00:00:00+00:00", skill_ids=[SK_A])

    def snapshot() -> int:
        return db.execute("SELECT COUNT(*) FROM user_skill_deadlines").fetchone()[0]

    before = snapshot()
    adv.advise_from_store(db, USER, at=AT)
    assert snapshot() == before


@pytest.mark.parametrize("kwargs, hint", [
    ({"due": "", "skill_ids": [SK_A]}, "时刻"),
    ({"due": "2026-12-20T00:00:00+00:00", "skill_ids": []}, "skill_ids"),
    ({"due": "2026-12-20T00:00:00+00:00", "skill_ids": SK_A}, "字符串"),
    ({"due": "2026-12-20T00:00:00+00:00", "skill_ids": [SK_A, ""]}, "空"),
])
def test_bad_input_is_refused(db, kwargs, hint):
    """空 due / 空技能表 / 把单个字符串当序列 / 列表里混空串，都必须在写之前停下。

    第二条尤其要紧：`set_user_skill_deadlines(due=..., skill_ids="sk-a")` 若被当成
    可迭代对象，会写出一个字符一行的垃圾数据——那是一眼看不出来的污染。
    """
    with pytest.raises(store.StoreError) as exc:
        store.set_user_skill_deadlines(db, USER, **kwargs)
    assert hint in str(exc.value)


def test_v13_migration_adds_only_the_new_table(tmp_path):
    """本仓库 v12 → v13 只加这一张表；再跑一次是空操作。"""
    conn = store.connect(tmp_path / "v12.db")
    conn.executescript(store.SCHEMA_SQL_V1 + store.SCHEMA_SQL_V2 + store.SCHEMA_SQL_V3
                       + store.SCHEMA_SQL_V5 + store.SCHEMA_SQL_V6 + store.SCHEMA_SQL_V7
                       + store.SCHEMA_SQL_V8 + store.SCHEMA_SQL_V10
                       + store.SCHEMA_SQL_V11 + store.SCHEMA_SQL_V12)
    conn.execute("PRAGMA user_version = 12")
    conn.commit()

    action = store.migrate(conn)
    assert action["from"] == 12 and action["to"] == 13
    assert action["added_tables"] == ["user_skill_deadlines"]
    again = store.migrate(conn)
    assert again["added_tables"] == [] and again["from"] == again["to"] == 13
    conn.close()
