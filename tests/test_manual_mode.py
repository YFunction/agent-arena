"""粘贴版做题（B-100）：A 底座 + 双击版（B-lite）。

这一页存在的唯一原因：**网页版聊天不会替学生调接口**。学生只能当"网线"，
AI 说一步、他贴一步。所以这里每一条判据都在守"搬运"这件事不出错：

1. 一步只算一次调用，序号由**服务端**给（学生改不了，刷新也不会重放）；
2. 抄错（工具名不在清单、抄漏必填参数）**不算一次调用**——那是他的手，不是 AI 的决定；
3. AI 写的重试要照做（`retry_on` / `attempts`），每次尝试各记一次；
4. 出现意外失败就停，剩下的交给 AI 决定（批量执行器不许替它拿主意）；
5. 交过卷之后一个字节都不再接受；
6. 双击版是一个 ASCII 文件、里面写着这条链接、不需要装 Python。

第 2 条是本轮最容易做错的地方：把"抄错"记成一次调用，学习者的能力账上会多出一条
他没犯过的错；反过来取值错（`limit=999`）必须照记，否则"参数乱加"这一维就白考了。
"""

from __future__ import annotations

import http.client
import re
import urllib.parse

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import auth  # noqa: E402
from arena import hosting  # noqa: E402
from arena import store  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import ui  # noqa: E402

TASK_ID = "dbg-001-order-report"
ADMIN = "k-manual"


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "manual.db"
    registry = api.TaskRegistry(ROOT / "tasks")
    api.bootstrap(db, registry)
    srv = api.make_server(db, port=0, quiet=True, admin_token=ADMIN)
    host, port = srv.server_address[:2]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sessions = hosting.SessionRegistry(ROOT / "tasks",
                                       conn_factory=lambda: store.connect(db))

    def call(method: str, path: str, *, form: dict | None = None):
        conn = http.client.HTTPConnection(host, port, timeout=20)
        body = None
        headers = {}
        m = re.match(r"^/s/([^/?#]+)", path)
        if m:
            try:
                sess = sessions.get(m.group(1))
            except hosting.HostError:
                sess = None
            if sess is not None:
                c = store.connect(db)
                try:
                    store.ensure_user(c, sess["user_id"])
                    headers["Cookie"] = "arena_login=" + auth.issue_login(c, sess["user_id"])
                finally:
                    c.close()
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers.update({"Content-Type": "application/x-www-form-urlencoded",
                            "Content-Length": str(len(body.encode()))})
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        text = resp.read().decode("utf-8")
        location = resp.getheader("Location")
        conn.close()
        return SimpleNamespace(status=resp.status, body=text, location=location,
                               headers=dict(resp.getheaders()))

    def calls(token: str) -> list[tuple]:
        conn = store.connect(db)
        try:
            return list(conn.execute(
                "SELECT call_index, name, http_status FROM session_calls "
                "WHERE token = ? ORDER BY call_index", (token,),
            ))
        finally:
            conn.close()

    try:
        yield SimpleNamespace(call=call, calls=calls, sessions=sessions, db=db,
                              submit=lambda payload: api.submit(
                                  payload, registry=registry,
                                  conn_factory=lambda: store.connect(db)))
    finally:
        srv.shutdown()
        srv.server_close()


def _token(env, user: str = "u-1") -> str:
    return env.sessions.create(TASK_ID, user_id=user)["token"]


def _paste(env, token: str, payload) -> SimpleNamespace:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return env.call("POST", f"/s/{token}/manual", form={"payload": text})


# ── 1. 页面本身 ─────────────────────────────────────────────────────────

def test_the_paste_page_says_the_rule_and_shows_the_next_index(env):
    """纪律、序号、工具清单三样都必须在，且这一页仍然只有侧栏那一段脚本。"""
    token = _token(env)
    page = env.call("GET", f"/s/{token}/manual")
    assert page.status == 200
    assert "AI 输出什么就贴什么，一个字都不要改" in page.body
    assert "这是第 <b>1</b> 次调用" in page.body
    for name in ("fetch_orders", "write_report"):
        assert name in page.body
    # 两条出口：回去做题 / 交卷
    assert f'href="/s/{token}"' in page.body and f'href="/s/{token}/submit"' in page.body
    # 双击版入口
    assert f"/s/{token}/manual/runner.bat" in page.body
    assert "<script" not in ui.strip_sidebar_script(page.body).lower()


def test_refresh_after_a_paste_does_not_run_anything_again(env):
    """POST 只回 303：结果由后面的 GET 从库里读。刷新那一下不会变成第二次调用。"""
    token = _token(env)
    first = _paste(env, token, {"tool": "fetch_orders",
                                "params": {"offset": 0, "limit": 10}})
    assert first.status == 303 and first.location.endswith("?after=0")
    assert len(env.calls(token)) == 1
    # 模拟刷新：同一个 GET 再来两次
    for _ in range(2):
        assert env.call("GET", first.location).status == 200
    assert len(env.calls(token)) == 1, "刷新（GET）把调用又执行了一遍"


# ── 2. 一步一条 / 一整段 ────────────────────────────────────────────────

def test_one_paste_is_one_call_and_the_result_comes_back(env):
    token = _token(env)
    result = _paste(env, token, {"tool": "fetch_orders", "params": {"offset": 0, "limit": 10}})
    assert result.status == 303
    rows = env.calls(token)
    assert [(r["call_index"], r["name"], r["http_status"]) for r in rows] == \
        [(1, "fetch_orders", 200)]
    page = env.call("GET", f"/s/{token}/manual?after=0")
    assert "第 1 次" in page.body and "200" in page.body
    assert "order_id" in page.body, "返回体没有回到页面上，学生拿什么贴给 AI"
    # 序号往上走：下一格是第 2 次
    assert "这是第 <b>2</b> 次调用" in page.body


def test_a_whole_plan_runs_in_order_with_the_retry_the_ai_asked_for(env):
    """一段计划按顺序跑；`retry_on` 命中的码照 AI 说的重试，每次尝试各记一次。"""
    token = _token(env)
    assert _paste(env, token, {"tool": "fetch_orders",
                               "params": {"offset": 0, "limit": 10}}).status == 303
    first = env.sessions.calls(token)[0][0]["body"]
    plan = [
        {"tool": "fetch_orders",
         "params": {"offset": 10, "limit": 10, "cursor": first["next_cursor"]},
         "retry_on": [500], "attempts": 2},
        {"tool": "write_report",
         "params": {"path": "/workspace/report.json", "content": "{\"valid_count\": 9}"}},
    ]
    result = _paste(env, token, plan)
    assert result.status == 303
    rows = [(r["call_index"], r["name"], r["http_status"]) for r in env.calls(token)]
    assert rows == [(1, "fetch_orders", 200),
                    (2, "fetch_orders", 500),      # 这道题的故障点，第一次照原样记
                    (3, "fetch_orders", 200),      # AI 写的重试
                    (4, "write_report", 200)]
    page = env.call("GET", f"/s/{token}/manual?after=0")
    assert "刚才执行了 4 次调用" in page.body


def test_a_failing_step_stops_the_plan(env):
    """没写 retry_on 的失败：停在那一步，后面的步骤不执行——那要 AI 来定。

    批量执行器若"跳过失败继续跑"，就把「它会不会重试、会不会换路」这一维考掉了。
    """
    token = _token(env)
    assert _paste(env, token, {"tool": "fetch_orders",
                               "params": {"offset": 0, "limit": 10}}).status == 303
    first = env.sessions.calls(token)[0][0]["body"]
    plan = [
        {"tool": "fetch_orders",
         "params": {"offset": 10, "limit": 10, "cursor": first["next_cursor"]}},  # 500，没写重试
        {"tool": "write_report", "params": {"path": "/workspace/report.json",
                                            "content": "{\"valid_count\": 9}"}},
    ]
    assert _paste(env, token, plan).status == 303
    rows = [(r["name"], r["http_status"]) for r in env.calls(token)]
    assert rows == [("fetch_orders", 200), ("fetch_orders", 500)], "失败之后还把下一贴上跑了一遍"
    page = env.call("GET", f"/s/{token}/manual?after=0")
    assert "后面的步骤没有执行" in page.body


# ── 3. 抄错不算账，取值错照记 ────────────────────────────────────────────

def test_a_transcription_mistake_is_not_recorded_as_a_call(env):
    """工具名抄错 / 抄漏必填参数：拒掉，且**一次都不记**。

    这是本页最重要的一条：粘贴版靠人手搬运，抄错是常事；记成一次调用，
    学习者的能力账上就多了一条他没犯过的错。
    """
    token = _token(env)
    typo = _paste(env, token, {"tool": "fetch_order", "params": {"offset": 0, "limit": 10}})
    assert typo.status == 400
    assert "不在这道题的清单里" in typo.body and "没有算作一次调用" in typo.body

    missing = _paste(env, token, {"tool": "fetch_orders", "params": {"offset": 0}})
    assert missing.status == 400
    assert "少了必填参数" in missing.body and "没有算作一次调用" in missing.body

    broken = _paste(env, token, '{"tool": fetch_orders,}')
    assert broken.status == 400 and "不是合法 JSON" in broken.body

    assert env.calls(token) == [], "抄错的三次被记成了三次调用"


def test_a_bad_value_from_the_ai_is_still_recorded(env):
    """取值错是 AI 的决定：照记，交卷时由判据说它错在哪。这是 R4 那一维。"""
    token = _token(env)
    result = _paste(env, token, {"tool": "fetch_orders",
                                 "params": {"offset": 0, "limit": 999}})
    assert result.status == 303
    rows = env.calls(token)
    assert len(rows) == 1 and rows[0]["http_status"] == 400, \
        "参数越界被当成抄写问题放过了——R4 会因此永远拿满分"


def test_a_plan_longer_than_the_limit_is_refused_before_anything_runs(env):
    token = _token(env)
    plan = [{"tool": "fetch_orders", "params": {"offset": 0, "limit": 10}}] * (
        hosting.MANUAL_MAX_STEPS + 1)
    result = _paste(env, token, plan)
    assert result.status == 400 and "最多" in result.body
    assert env.calls(token) == []


# ── 4. 交过卷就关窗 ─────────────────────────────────────────────────────

def test_after_submitting_the_box_disappears_and_post_is_refused(env):
    token = _token(env)
    cursor = None
    for offset in (0, 10, 10):
        params = {"offset": offset, "limit": 10}
        if offset > 0:
            params["cursor"] = cursor
        _idx, status, body = env.sessions.call(token, "fetch_orders", params)
        if status == 200:
            cursor = body.get("next_cursor")
    env.sessions.call(token, "write_report", {"path": "/workspace/report.json",
                                              "content": json.dumps({"valid_count": 9})})
    env.sessions.grade(token, env.submit)

    before = len(env.calls(token))
    page = env.call("GET", f"/s/{token}/manual")
    assert 'name="payload"' not in page.body, "交过卷还留着粘贴框"
    assert "这次已经交过卷了" in page.body

    refused = _paste(env, token, {"tool": "fetch_orders", "params": {"offset": 0, "limit": 10}})
    assert refused.status == 409
    assert len(env.calls(token)) == before, "交卷之后又记了一次调用"


# ── 5. 双击版（B-lite） ─────────────────────────────────────────────────

def test_the_runner_is_one_ascii_file_with_the_link_inside(env):
    """一个文件、纯 ASCII、写着这条链接、自带 PowerShell、要 plan.json。

    为什么盯 ASCII：`cmd` 默认代码页是 936/437，中文注释到别人机器上会变成乱码，
    最坏的情况是把一行代码变成另一行。学生看的中文说明在网页上。
    """
    token = _token(env)
    got = env.call("GET", f"/s/{token}/manual/runner.bat")
    assert got.status == 200
    assert "attachment" in got.headers.get("Content-Disposition", "")
    assert "arena-run.bat" in got.headers.get("Content-Disposition", "")
    body = got.body
    assert all(ord(ch) < 128 for ch in body), "这个文件里混进了非 ASCII 字符"
    assert f"/s/{token}" in body, "文件里没有这条链接——双击就不知道该发给谁"
    assert "plan.json" in body and "-ExecutionPolicy Bypass" in body
    assert body.count("#PS_BEGIN") == 2, "自解压标记应恰好出现两次（命令里一次、正文开头一次）"


def test_runner_treats_request_host_as_data():
    # The Host header is request-controlled and becomes part of a downloaded script.
    hostile = 'http://host"; Write-Output injected; #'
    script = hosting.render_runner_bat("safe-token", hostile)
    assert "$Base = 'http://host\"; Write-Output injected; #/s/safe-token'" in script
    assert '$Base = "http://host' not in script

    quoted = hosting.render_runner_bat("safe-token", "http://exa'mple")
    assert "$Base = 'http://exa''mple/s/safe-token'" in quoted


def test_both_routes_are_reachable_from_the_pages_themselves(env):
    """两条路要能从**页面上点到**，不是只有知道地址的人能用。

    这条补的是功能做完之后剩下的那半件事：`/manual` 早就存在，可做题页
    除了"地址前缀"四个字什么都没提——只有网页版 AI 的学生看到那四个字就卡住了，
    他既不知道有这个页面，也不会去猜地址。所以判据盯的是**入口链**：
    做题页有链接 → 须知页写着两条路 → 点进去真能拿到能贴的框。
    """
    token = _token(env)

    # 本文件里的 env.call 返回带 .status / .body 的对象（不是二元组），与
    # test_personal_pages 的约定不同——两边各自成形，别互相抄。
    got = env.call("GET", f"/s/{token}")
    assert got.status == 200
    landing = got.body
    assert f'href="/s/{token}/manual"' in landing, "做题页没有指向粘贴版的链接"
    assert "粘贴版" in landing, "链接有了，但旁边没说要它干什么"

    got = env.call("GET", f"/s/{token}/guide")
    assert got.status == 200
    assert "粘贴版做题" in got.body, "须知页没讲第一种做法"
    assert "双击版" in got.body, "须知页没讲第二种做法"

    got = env.call("GET", f"/s/{token}/manual")
    assert got.status == 200
    assert 'name="payload"' in got.body, "点了链接却拿不到能贴进内容的框"


def test_in_page_links_are_relative_so_a_port_or_proxy_change_still_works(env):
    """站内跳转不许写死绝对地址。

    这一页同时有两个根：`root` 是**给助手打的地址**（`http://host:port/s/<token>`），
    `path_root` 是站点内的相对根。导航写成前者的地方，在本机 127.0.0.1:8080 下
    恰好也是对的——所以它不会在本地暴露；等换了端口或挂到反向代理后面，
    学生点「交卷」就落到旧地址的 404，而首页本身看着一切正常。
    B-101 修掉的正是这条：粘贴版链接与交卷按钮当时都用了绝对根。
    """
    token = _token(env)
    got = env.call("GET", f"/s/{token}")
    assert got.status == 200
    for path in ("/submit", "/manual"):
        assert f'href="/s/{token}{path}"' in got.body, f"{path} 的链接不是站内相对地址"
