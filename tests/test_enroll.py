"""办一个班的两个命令（B-99）：`enroll`（名单 → 链接）与 `board`（按人看进度）。

为什么单独一个文件：这两条是**老师在学期里会反复跑**的入口，跑错一次不会报错，
只会让数据悄悄错下去。四类"看着成功、实际错"的失败各有一条判据：

1. **重跑一次多出一倍链接**：同一个学生同一道题两条并行链接，复习项按人算，谁也不知道
   他做的是哪一条；
2. **两个人共用一个学号**：掌握度与复习队列被合并成一个人，而且两串链接都能正常做题；
3. **名单里有一行空学号 / 带空格**：静默跳过，那个学生整学期没有链接，没人发现；
4. **`board` 把"同一道题做三次"算成三题**：老师以为他练了三道，其实只练了一道。

另有一条口径判据：`board` **不排名**（排序是"该催谁"的顺序，不是名次），
也不出现在页面上会让两个人互相比数的字段。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import hosting  # noqa: E402
from arena import store  # noqa: E402
from arena import submission_api as api  # noqa: E402

TASK_A = "dbg-001-order-report"
TASK_B = "ret-001-refund-503"


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "class.db"
    registry = api.TaskRegistry(ROOT / "tasks")
    api.bootstrap(db, registry)
    sessions = hosting.SessionRegistry(ROOT / "tasks",
                                       conn_factory=lambda: store.connect(db))
    conn = store.connect(db)
    try:
        yield SimpleNamespace(db=db, registry=registry, sessions=sessions, conn=conn,
                              tmp=tmp_path,
                              submit=lambda payload: api.submit(
                                  payload, registry=registry,
                                  conn_factory=lambda: store.connect(db)))
    finally:
        conn.close()


def _paged(env, token: str) -> None:
    cursor = None
    for offset in (0, 10, 10):
        params = {"offset": offset, "limit": 10}
        if offset > 0:
            params["cursor"] = cursor
        _idx, status, body = env.sessions.call(token, "fetch_orders", params)
        if status == 200:
            cursor = body.get("next_cursor")


def _submit(env, user_id: str, *, task_id: str = TASK_A, content: dict | None = None) -> str:
    """做一份 dbg-001 的卷子并交卷，返回 token。默认交一份**做错的**（9 条、100 元）。"""
    token = env.sessions.create(task_id, user_id=user_id)["token"]
    _paged(env, token)
    env.sessions.call(token, "write_report", {
        "path": "/workspace/report.json",
        "content": json.dumps(content or {"valid_count": 9, "total_amount": 100}),
    })
    env.sessions.grade(token, env.submit)
    return token


def _roster(env, text: str, name: str = "roster.csv") -> Path:
    path = env.tmp / name
    path.write_text(text, encoding="utf-8")
    return path


# ── 1. 名单 → 每人每题一条 ───────────────────────────────────────────────

def test_each_student_gets_exactly_one_link_per_task(env):
    students = hosting.read_roster(_roster(env, "学号,姓名\n2023001,张三\n2023002,李四\n"))
    rows = hosting.enroll(env.sessions, env.conn, students, [TASK_A, TASK_B],
                          base_url="http://10.0.0.5:8080")
    assert len(rows) == 4, "2 人 × 2 题 应有 4 条"
    assert len({row["token"] for row in rows}) == 4, "有两条链接是同一个 token"
    assert [row["student_id"] for row in rows] == ["2023001", "2023001", "2023002", "2023002"]
    for row in rows:
        assert row["url"] == f"http://10.0.0.5:8080/s/{row['token']}"
    # 姓名只在建库时写一次：老师在名单里填的名字要能出现在学情表上
    assert {row["name"] for row in rows if row["student_id"] == "2023001"} == {"张三"}
    assert hosting.board(env.conn)[0]["name"] in {"张三", "李四"}


def test_running_enroll_again_does_not_double_the_links(env):
    """老师会在学期中重跑（加人、加题）。重跑**不许**让任何人多出一条并行的链接。"""
    path = _roster(env, "学号,姓名\n2023001,张三\n2023002,李四\n")
    first = hosting.enroll(env.sessions, env.conn, hosting.read_roster(path),
                           [TASK_A, TASK_B], base_url="http://h")
    count = env.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    again = hosting.enroll(env.sessions, env.conn, hosting.read_roster(path),
                           [TASK_A, TASK_B], base_url="http://h")
    assert env.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == count
    assert [row["token"] for row in first] == [row["token"] for row in again], \
        "第二次拿到的是另一批链接——那等于同一个人同一道题两条链接"
    assert {row["status"] for row in again} == {"复用"}


def test_a_submitted_link_is_reissued_only_when_asked(env):
    """交过卷的那条默认不重发；要重做必须显式 `--redo`（否则一条命令就把全班清零重来）。"""
    path = _roster(env, "学号\n2023001\n")
    hosting.enroll(env.sessions, env.conn, hosting.read_roster(path), [TASK_A],
                   base_url="http://h")
    token = env.conn.execute(
        "SELECT token FROM sessions WHERE user_id = '2023001'").fetchone()["token"]
    _paged(env, token)
    env.sessions.call(token, "write_report", {"path": "/workspace/report.json",
                                              "content": json.dumps({"valid_count": 9})})
    env.sessions.grade(token, env.submit)

    kept = hosting.enroll(env.sessions, env.conn, hosting.read_roster(path), [TASK_A],
                          base_url="http://h")
    assert kept[0]["status"] == "已交卷" and kept[0]["token"] == token
    fresh = hosting.enroll(env.sessions, env.conn, hosting.read_roster(path), [TASK_A],
                           base_url="http://h", redo=True)
    assert fresh[0]["status"] == "新发" and fresh[0]["token"] != token


# ── 2. 名单本身不许被猜 ──────────────────────────────────────────────────

def test_the_roster_rejects_silent_data_loss(env):
    """空名单 / 重复学号 / 空学号 / 学号带空格：四种都报错，一种都不许静默跳过。

    静态跳过比报错危险得多：少发一条链接，那节课那个学生就坐着，而命令输出写着"成功"。
    """
    cases = {
        "空文件": "",
        "只有表头": "学号,姓名\n",
        "学号重复": "学号,姓名\n2023001,张三\n2023001,李四\n",
        "空学号": "学号,姓名\n2023001,张三\n,李四\n",
        "学号带空格": "学号,姓名\n2023 001,张三\n",
    }
    for label, text in cases.items():
        with pytest.raises(hosting.HostError) as caught:
            hosting.read_roster(_roster(env, text, name=f"{label}.csv"))
        assert caught.value.status == 400, label
    # 报错里要能定位到人 / 行：只说"名单有问题"，老师得自己数到第几行
    dup = _roster(env, "学号,姓名\n2023001,张三\n2023001,李四\n", name="dup.csv")
    with pytest.raises(hosting.HostError) as caught:
        hosting.read_roster(dup)
    assert "2023001" in str(caught.value)


def test_a_roster_without_a_header_is_still_readable(env):
    """导出工具常不给表头。第一列学号、第二列姓名，照样能读。"""
    students = hosting.read_roster(_roster(env, "2023001,张三\n2023002\n"))
    assert students == [{"student_id": "2023001", "name": "张三"},
                        {"student_id": "2023002", "name": ""}]


# ── 3. 学情表按「人」算，不按「链接」算 ──────────────────────────────────

def test_board_counts_a_task_once_even_if_it_was_redone_three_times(env):
    "同一道题做三次，是练了一道，不是三道。"
    for _ in range(3):
        _submit(env, "2023001")
    rows = hosting.board(env.conn)
    mine = [row for row in rows if row["student_id"] == "2023001"][0]
    assert mine["links"] == 3, "三条链接本身是事实，要照实说"
    assert mine["done"] == 1, "同一道题重做三次被算成了三题"
    assert mine["passed"] == 0
    assert mine["avg"] is not None and 0.0 <= mine["avg"] < 1.0


def test_board_puts_the_people_who_never_started_first(env):
    """这张表是催办清单：还没开始的人排最前。但它不是排行榜——不印名次。"""
    _submit(env, "2023002")
    hosting.enroll(env.sessions, env.conn,
                   [{"student_id": "2023001", "name": "张三"},
                    {"student_id": "2023003", "name": "王五"}],
                   [TASK_A], base_url="http://h")
    rows = hosting.board(env.conn)
    assert [row["student_id"] for row in rows][:2] == ["2023001", "2023003"], \
        "没开始的人没有排在最前"
    assert "rank" not in rows[0] and "名次" not in rows[0]


def test_board_separates_passed_from_merely_done(env):
    """'做过'与'通过'是两件事：做错的显示 0 通过，不能因为交过卷就算过。"""
    _submit(env, "2023001")                       # 做错的
    _submit(env, "2023002", content={"valid_count": 17, "total_amount": 1837.99})
    by_id = {row["student_id"]: row for row in hosting.board(env.conn)}
    assert by_id["2023001"]["done"] == 1 and by_id["2023001"]["passed"] == 0
    assert by_id["2023002"]["done"] == 1 and by_id["2023002"]["passed"] == 1
    # 满分却没讲：第二个人交了一份满分、但没写复述
    assert by_id["2023002"]["silent_perfect"] == 1
    assert by_id["2023001"]["silent_perfect"] == 0
