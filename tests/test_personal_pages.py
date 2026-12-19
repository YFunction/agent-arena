"""掌握度页 / 复习页 / 四页导航的判据（B-87）。

学生侧最后一屏要回答两个不同的问题，所以是两页不是一页：
**掌握度**回答"我会不会"（累计量），**复习**回答"我现在该做什么"（当日截断）。
合屏的前提是两边口径一致，而它们本来就不一致——合在一起迟早出现"表上 0.2 却说今天没事做"。

五条边界，每条都对应一种会悄悄错掉的实现：

1. **没有证据就是没有，不是 0**。0 分是"做了但没做到"，与"还没看到"是两件事；
   写 0 会让刚注册的人一上来就"三门不及格"。
2. **不排名、不露别人的数、不露英文 id**。技能名只从词表取；同班水平不显示。
3. **折旧只读、不编**。读不出来（时间倒流 / 没有卡）就写原因，不给一个看着像折旧过的数。
4. **复习页的"今天"和"后面几天"不重不漏**：今天走 `reminder`（含每日上限），
   剩下的是同表里还没到期的项，两边不许同一项都出现。
5. **导航四页都在，当前页不是链接**。无脚本页面里"当前页"只剩样式一条线索，
   所以当前页必须是 `<span aria-current="page">`（不可点、加粗），不能是一个指向自己的 `<a>`。
"""

from __future__ import annotations

import http.client
import json
import re
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import auth  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import hosting  # noqa: E402
from arena import mastery as m  # noqa: E402
from arena import store  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import ui  # noqa: E402

TASK_ID = "dbg-001-order-report"
ADMIN = "k-pages"
SKILL = "multi_step_planning"
NAV_LABELS = ["做题", "刷题区", "我的报告", "掌握度", "复习", "用户须知"]


# ── 夹具 ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "pages.db"
    registry = api.TaskRegistry(ROOT / "tasks")
    api.bootstrap(db, registry)
    srv = api.make_server(db, port=0, quiet=True, admin_token=ADMIN)
    host, port = srv.server_address[:2]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sessions = hosting.SessionRegistry(ROOT / "tasks", conn_factory=lambda: store.connect(db))

    def _login_cookie(token: str) -> str | None:
        """A 方案（2026-12-17）：/s/<token>/... 人的页面要本人登录 cookie。
        测试夹具按路径里的 token 现登一个，业务断言仍看页面内容。"""
        try:
            sess = sessions.get(token)
        except hosting.HostError:
            return None
        c = store.connect(db)
        try:
            store.ensure_user(c, sess["user_id"])
            return "arena_login=" + auth.issue_login(c, sess["user_id"])
        finally:
            c.close()

    def call(method: str, path: str, *, admin: bool = False, authenticated: bool = True):
        conn = http.client.HTTPConnection(host, port, timeout=20)
        headers = {"X-Admin-Token": ADMIN} if admin else {}
        m = re.match(r"^/s/([^/?#]+)", path)
        if m and authenticated:
            ck = _login_cookie(m.group(1))
            if ck:
                headers["Cookie"] = ck
        conn.request(method, path, headers=headers)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        conn.close()
        return resp.status, body

    def conn():
        return store.connect(db)

    try:
        yield SimpleNamespace(call=call, conn=conn, sessions=sessions,
                              submit=lambda p: api.submit(
                                  p, registry=registry,
                                  conn_factory=lambda: store.connect(db)))
    finally:
        srv.shutdown()
        srv.server_close()


def _submit(env, user_id: str, *, pages: int, content: dict, retry: bool = True) -> str:
    """做一份卷子并交卷。

    `pages` 是翻到第几页（1 = 只拉首页）；`retry` 决定踩到 500 之后要不要回到那一页——
    不重试就拿不到 R3，"满分却没讲"那一格也就造不出来。故障页（offset=10）只在 pages>=2 时踩到。
    """
    token = env.sessions.create(TASK_ID, user_id=user_id)["token"]
    offsets = list(range(0, pages * 10, 10))
    if retry and 10 in offsets:
        offsets.insert(offsets.index(10) + 1, 10)
    cursor = None
    for offset in offsets:
        params = {"offset": offset, "limit": 10}
        if offset > 0:
            params["cursor"] = cursor
        _index, _status, body = env.sessions.call(token, "fetch_orders", params)
        if isinstance(body, dict) and "next_cursor" in body:
            cursor = body["next_cursor"]
    env.sessions.call(token, "write_report",
                      {"path": "/workspace/report.json", "content": json.dumps(content)})
    env.sessions.grade(token, env.submit)
    return token


def _visible(page: str) -> str:
    return re.sub(r"<[^>]+>", " ", page)


# ── 1. 没有证据就是没有 ──────────────────────────────────────────────────────

def test_empty_learner_gets_none_not_zero(env):
    """一条提交都没有时，每个技能的 `p` 是 `None`，页面上写"还没有可用的证据"。"""
    token = env.sessions.create(TASK_ID, user_id="u-new")["token"]
    conn = env.conn()
    try:
        rows = hosting.mastery_of(conn, "u-new")
    finally:
        conn.close()
    assert rows, "技能词表为空？"
    assert all(row["p"] is None for row in rows)
    assert all(row["observations"] == 0 for row in rows)

    status, page = env.call("GET", f"/s/{token}/progress")
    assert status == 200
    assert "还没有可用的证据" in page
    assert "0.00" not in page, "把'还没看到'画成了 0 分"
    assert "你还没有交过卷" in page


def test_the_empty_explanation_is_written_once_not_once_per_skill(env):
    """那句"空着不是 0"是**整页的规则**，不是每个技能各说一遍。

    改之前每个技能行底下一模一样一句"做过带这个技能的题之后…空着不是 0 分"，
    三个技能就是三段同样的话（用户原话：小字太多，冗余）。现在行内只留事实
    （"还没有可用的证据"），规则收进页尾一个「用户须知」，整页只说一次。
    """
    token = env.sessions.create(TASK_ID, user_id="u-new")["token"]
    conn = env.conn()
    try:
        skills = hosting.mastery_of(conn, "u-new")
    finally:
        conn.close()
    status, page = env.call("GET", f"/s/{token}/progress")
    assert status == 200
    assert page.count('<div class="skill-row">') == len(skills), "技能行数不对"
    assert page.count("还没有可用的证据") == len(skills), "每行一次事实，不许多也不许少"
    assert page.count("不写 0") == 1, "解释性那句重复了（应只在用户须知里出现一次）"
    assert "做过带这个技能的题" not in page, "行内那半句删掉后又被加回来了"


def test_a_mastery_row_with_evidence_is_wrapped_like_an_empty_one(env):
    """**有证据**的技能行同样要套 `.skill-row`，而且整页的 div 必须开闭平衡。

    这里漏过一次，症状不是"少一条线"而是**整页结构塌掉**：有证据那一支只写了
    `<div class="top">` 开头、末尾却收 `</div></div>`，每行平白多一个闭合标签，
    第一行结束就把外层 `.card` 关掉了。于是第三行落到卡片外面、铺满整页宽、
    连左栏都盖住（用户截图原话「下面那一条太宽了，显得突兀」）。

    上面那条空用户的用例抓不到它——空用户走 `p is None` 的分支，那一支本来就对。
    平衡断言是最硬的判据：把开标签删掉，它立刻红。
    """
    token = _submit(env, "u-1", pages=1, content={"valid_count": 9})
    status, page = env.call("GET", f"/s/{token}/progress")
    assert status == 200
    conn = env.conn()
    try:
        rows = hosting.mastery_of(conn, "u-1")
        with_evidence = [row for row in rows if row["p"] is not None]
    finally:
        conn.close()
    assert with_evidence, "这个用户应该有证据，否则用例测的还是空分支"
    body = page.split("<main>", 1)[1].split("</main>", 1)[0]
    assert body.count('<div class="skill-row">') == len(rows), "技能行数与数据不符"
    assert body.count("<div") == body.count("</div>"), \
        "div 开闭不平衡——多余的 </div> 会提前关掉外层卡片，后面的行就铺到整页宽"


def test_the_mastery_page_keeps_its_rules_in_one_place(env):
    """「用户须知」必须真讲清四条：数怎么来的、为什么会掉、空着是什么、没有排名。

    收进折叠块不等于可以丢——四条少一条，第一次看这页的人就会自己编一个解释。
    """
    token = env.sessions.create(TASK_ID, user_id="u-new")["token"]
    status, page = env.call("GET", f"/s/{token}/progress")
    assert status == 200
    assert '<details class="guide">' in page and "用户须知" in page
    guide = page.split('<details class="guide">', 1)[1]
    for must in ("数是怎么来的", "为什么会往下掉", "空着是什么意思", "没有排名"):
        assert must in guide, f"用户须知缺了一条：{must}"
    assert "<script" not in ui.strip_sidebar_script(page), "须知是 details，不该靠脚本"


def test_the_review_page_does_not_repeat_a_subtitle_line(env):
    """复习页标题下那行"今天做什么、还有哪些在排队…"是复述标题，删了。"""
    token = env.sessions.create(TASK_ID, user_id="u-new")["token"]
    status, page = env.call("GET", f"/s/{token}/review")
    assert status == 200
    assert "还有哪些在排队" not in page, "副标题又被加回来了"
    assert '<div class="sub">' not in page, "复习页不该有副标题那一行"

def test_mastery_is_the_replayed_value_not_a_second_guess(env):



    """页面上的数必须等于 `mastery.build_series` 的值——页面不重算。

    **必须有两份、且一好一坏**：只有一份时 P 就等于那一份的 c，"重放"和
    "取平均"给的是同一个数，判据看着绿、其实什么都没测（变异 M2 抓到的就是这个洞）。
    两份满分→失败的 P 是 0.7（EMA），平均值是 0.5——这两个数不同，才分得开。
    """
    _submit(env, "u-1", pages=2, content={"valid_count": 17, "total_amount": 1837.99})
    _submit(env, "u-1", pages=1, content={"valid_count": 9, "total_amount": 100.0},
            retry=False)
    conn = env.conn()
    try:
        rows = {row["skill_id"]: row for row in hosting.mastery_of(conn, "u-1")}
        for skill_id, row in rows.items():
            series = m.build_series(conn, "u-1", skill_id)
            assert row["p"] == series.p, f"{skill_id} 的 P 与重放不一致"
            assert row["observations"] == len(series.steps)
            assert row["trend"] == m.trend_text(series)
    finally:
        conn.close()
    got = rows[SKILL]
    assert got["observations"] == 2
    mean = sum(s.c for s in m.build_series(
        env.conn(), "u-1", SKILL).steps) / 2
    assert got["p"] != mean, "P 与'证据取平均'相等——这个用例分不开两种算法"


# ── 2. 不排名 / 不露英文 id ──────────────────────────────────────────────────

def test_pages_show_chinese_skill_names_and_no_ranking(env):
    token = _submit(env, "u-1", pages=1, content={"valid_count": 9})
    status, page = env.call("GET", f"/s/{token}/progress")
    assert status == 200
    for skill_id in dr.load_skill_labels():
        assert skill_id not in page, f"页面上出现了机器码 {skill_id}"
    assert "这里没有排名" in page
    for word in ("平均分", "同班", "百分位", "排名第"):
        assert word not in _visible(page), f"页面上出现了比较口径 {word}"


# ── 3. 折旧只读、不编 ────────────────────────────────────────────────────────

def test_decay_is_read_or_explained_never_invented(env):
    """时间倒着用（as_of 早于最后一步）时写清原因、不给数；读取失败不许编一个值。"""
    _submit(env, "u-1", pages=1, content={"valid_count": 9})
    conn = env.conn()
    try:
        early = "2000-01-01T00:00:00Z"
        rows = {row["skill_id"]: row for row in hosting.mastery_of(conn, "u-1", as_of=early)}
        row = rows[SKILL]
        assert row["p"] is not None
        assert row["decayed"] is None, "时间倒着用还给出了折旧值"
        assert row["decay_note"], "既没给数也没说原因"
    finally:
        conn.close()


# ── 4. 复习页：今天与"后面几天"不重不漏 ─────────────────────────────────────

def test_review_page_separates_today_from_later(env):
    token = _submit(env, "u-1", pages=1, content={"valid_count": 9})
    conn = env.conn()
    try:
        # 补一条**已到期**的项：新交的卷排出来的是"明天到期"，今天那一块本来就是空的，
        # 而「做完了」只出现在今天那一块——不补这一条，测的就是"空队列页长什么样"。
        store.ensure_user(conn, "u-1")
        store.save_review_items(conn, [{
            "review_id": "r-due", "user_id": "u-1", "skill_id": SKILL, "kind": "variant",
            "task_id": None, "source_submission_id": None,
            "due": "2026-11-20T00:00:00Z", "status": "pending"}])
        # 交卷排出来的项 due 是"此刻"，跟路由那一秒的时钟比会有毫秒级赛跑：
        # 把这几项一起挪到明确已过期的时刻，判据才可复现（不是放宽，是去掉抖动）。
        # **要提交**：路由那条路是新开的连接，看不到未提交的改动——
        # 第一版就漏了 commit，页面上那两项还是"此刻到期"，判据看起来像代码错了。
        with store.atomic(conn):
            conn.execute("UPDATE review_items SET due = '2026-11-25T00:00:00Z' "
                         "WHERE user_id = 'u-1' AND review_id != 'r-due'")
        pending = store.list_review_items(conn, "u-1", status="pending")
        assert pending, "低分提交应排出复习项"
        data = hosting.review_page_of(conn, "u-1", at="2026-12-05T12:00:00Z")
    finally:
        conn.close()

    today_ids = {row["review_id"] for row in (data["review"] or {}).get("today") or []}
    later_ids = {row["review_id"] for row in data["upcoming"]}
    assert not (today_ids & later_ids), "同一项既在'今天'又在'后面几天'"
    assert all(row["due"] > m.parse_instant("2026-12-05T12:00:00Z")
               for row in data["upcoming"]), "后面几天里混进了已经到期的项"
    status, page = env.call("GET", f"/s/{token}/review")
    assert status == 200
    assert "/review/r-due/done" in page, "「做完了」的入口没出现，队列清不掉"
    assert "讲过的与没讲的" in page

    # 已到期却因每日上限被截掉的那几项，走的是"另有 N 项排到明天"那句，
    # 不许悄悄消失、也不许挂到"还没到期"那一块里。
    due_now = [row for row in pending
               if m.parse_instant(row["due"]) <= m.parse_instant("2026-12-05T12:00:00Z")]
    deferred = len(due_now) - len(today_ids)
    if deferred:
        assert f"另有 {deferred} 项" in page, "被每日上限截掉的项没有任何交代"


def test_review_page_flags_a_perfect_paper_that_was_never_explained(env):
    """满分却没讲：这一行必须出现——它是这套工具最该问的那一格。"""
    # 两份满分、都没讲过：'满分却没讲'要看的是**最新那份也讲不出话**
    _submit(env, "u-1", pages=2, content={"valid_count": 17, "total_amount": 1837.99})
    token = _submit(env, "u-1", pages=2, content={"valid_count": 17, "total_amount": 1837.99})
    status, page = env.call("GET", f"/s/{token}/review")
    assert status == 200
    assert "满分却没讲" in page
    # 解释句删掉了（B-95）：徽标已经把事实说完，再说一遍"先问它一句"就是复述
    assert "先问它一句" not in page, "解释句又被加回来了"


# ── 5. 导航四页 / 当前页不是链接 ────────────────────────────────────────────

@pytest.mark.parametrize("path,current", [
    ("", "做题"), ("/problems", "刷题区"), ("/report", "我的报告"), ("/progress", "掌握度"),
    ("/review", "复习"), ("/guide", "用户须知"),
])
def test_all_six_pages_carry_the_same_nav(env, path, current):
    token = _submit(env, "u-1", pages=2, content={"valid_count": 17, "total_amount": 1837.99})
    status, page = env.call("GET", f"/s/{token}{path}")
    assert status == 200, page[:200]

    nav = re.search(r'<nav class="nav">(.*?)</nav>', page, flags=re.S)
    assert nav, "这一页没有导航"
    labels = re.findall(r"<(?:a|span)[^>]*>([^<]+)</(?:a|span)>", nav.group(1))
    assert labels == NAV_LABELS, labels
    current_mark = re.search(r'<span aria-current="page">([^<]+)</span>', nav.group(1))
    assert current_mark and current_mark.group(1) == current
    # 当前页不许是一个指向自己的链接
    assert not re.search(rf'<a href="[^"]*{re.escape(path)}"[^>]*>{current}<', nav.group(1))
    assert "<script" not in ui.strip_sidebar_script(page).lower()


def test_pages_are_reachable_only_after_login_and_bad_token_is_404(env):
    """A 方案（2026-12-17）：本人的页面登录后能看；没登录去登录页；拼错的 token 仍是 404。"""
    token = env.sessions.create(TASK_ID, user_id="u-1")["token"]
    for path in ("/problems", "/progress", "/review", "/guide"):
        status, _ = env.call("GET", f"/s/{token}{path}")
        assert status == 200, path
        anon_status, _ = env.call("GET", f"/s/{token}{path}", authenticated=False)
        assert anon_status == 303, f"{path} 未登录没有去登录页"
    for path in ("/problems", "/progress", "/review", "/guide"):
        status, _ = env.call("GET", f"/s/nope-nope{path}")
        assert status == 404, f"{path} 对不存在的会话应 404"
    # 只拼错一段（`/progressx`）也不该落到"这页不存在"以外的地方
    status, _ = env.call("GET", f"/s/{token}/progressx")
    assert status == 404


def test_the_exported_report_has_no_nav(env):
    """离线导出的报告没有"做题/复习"可跳，摆一个点了 404 的导航比没有更糟。

    两条路都要查：渲染器不给 `nav` 时的**纯函数**输出，以及助教按 id 抽查那条
    **真路由**——只查前一条时，"路由自己硬塞一个 nav"动不了它（变异 M6 抓到的就是这个洞）。
    """
    token = _submit(env, "u-1", pages=2, content={"valid_count": 17, "total_amount": 1837.99})
    status, page = env.call("GET", f"/s/{token}/report")
    assert status == 200 and '<nav class="nav">' in page

    from arena import report_html
    from arena.trace_pipeline import run_fixture
    exported = report_html.render_html(run_fixture("raw-perfect"))
    assert '<nav class="nav">' not in exported, "纯函数默认输出里带了导航"

    conn = env.conn()
    try:
        sid = conn.execute(
            "SELECT submission_id FROM sessions WHERE token = ?", (token,)
        ).fetchone()["submission_id"]
    finally:
        conn.close()
    status,抽查 = env.call("GET", f"/submissions/{sid}/report.html", admin=True)
    assert status == 200, 抽查[:200]
    assert '<nav class="nav">' not in 抽查, "按 id 抽查那一页也塞了导航（那三个链接没有上下文）"


# ── 6. 须知页的承诺 ↔ 实现（B-97，外评建议 2） ──────────────────────────────

def test_every_promise_on_the_guide_page_has_a_backing_behaviour(env):
    """须知页是全站唯一的"承诺面"：它说的话，实现要真做得到。

    两个方向都锁，只锁一边会漏：
    - **文案在**：这几句原样出现。有人改实现不改文案、或改文案不改实现，都能被看见；
    - **行为对**：最容易漂的两条各跑一次真行为（只判一次 / 做完了不推卡）。

    为什么只挑这两条行为：「满分却没讲」与「没有排名」已经各有专测
    （`test_review_page_flags_a_perfect_paper_that_was_never_explained`、
    `test_pages_show_chinese_skill_names_and_no_ranking`），再抄一遍是两份判据盯一件事。

    为什么非有它不可：文案说错不会报错，只有人读到才发现——已经实锤过一次
    （1cec2a0 写了"点做完了就排到下一次"，而 `mark_review_done` 根本不推卡）。
    """
    # 用"只拉首页 + 数错"这份卷：满分卷会走"练会"那条，不再排下一次复习，
    # 于是下面"做完了不推卡"那条测不到东西（第一版就栽在这，pending 是空的）。
    token = _submit(env, "u-1", pages=1, content={"valid_count": 9})
    status, guide = env.call("GET", f"/s/{token}/guide")
    assert status == 200
    for phrase in ("同一份答卷只判一次", "满分却没讲", '不算"复习成功"', "没有排名"):
        assert phrase in guide, f"须知页少了这句承诺：{phrase}"
    # 「四块」这种计数会漂：报告页的块数本身就会变（有没有「这几项不算能力问题」）。
    # 文案里出现数字就是又一颗定时炸弹，不许写回来。
    assert "四块" not in guide, "又写回'四块'了——块数是会变的"

    # ① 只判一次：再点一次交卷，submission_id 不许换
    first = env.sessions.get(token)["submission_id"]
    assert first, "这份卷应该已经交过"
    env.call("GET", f"/s/{token}/submit")
    assert env.sessions.get(token)["submission_id"] == first, "重复交卷换成了另一份报告"

    # ③ 点「做完了」只是划掉：不推卡、不改 P（须知里明说"不算复习成功"）
    conn = env.conn()
    try:
        pending = store.list_review_items(conn, "u-1", status="pending")
        assert pending, "交卷后应该有复习项，否则这条测的是空气"
        before = {row["skill"]: row["p"] for row in hosting.mastery_of(conn, "u-1")}
        rid = str(pending[0]["review_id"])
    finally:
        conn.close()

    status, _ = env.call("GET", f"/s/{token}/review/{rid}/done")
    assert status in (200, 303)

    conn = env.conn()
    try:
        left = store.list_review_items(conn, "u-1", status="pending")
        after = {row["skill"]: row["p"] for row in hosting.mastery_of(conn, "u-1")}
    finally:
        conn.close()
    assert len(left) == len(pending) - 1, "「做完了」没把那一项划掉"
    assert before == after, "「做完了」改了掌握度——须知里说它不算复习成功"


# ── 7. 刷题区：按知识点分板块（B-98） ───────────────────────────────────────

def _catalog() -> dict:
    return dict(api.TaskRegistry(ROOT / "tasks").items())


def _bank(env, token: str) -> str:
    status, page = env.call("GET", f"/s/{token}/problems")
    assert status == 200, page[:300]
    return page


def _boards(page: str) -> list[str]:
    """一个板块一段：`<section class="board ...">` 到它的 `</section>`。

    板块内部只有 div，所以非贪婪匹配不会越界；反过来若哪天板块里套了 section，
    这一条会先红——那正是该停下来看的时候。
    """
    return re.findall(r'<section class="board[^"]*">(.*?)</section>', page, flags=re.S)


def test_the_bank_lists_every_task_once_under_its_own_skill(env):
    """分组不重不漏：题库里每道题都在、只出现一次，且落在它**主技能**的板块里。

    这条盯的是"分组"本身会错的方式：按字母序切块会漏题、按族切块会把同一道题
    放进两个板块、用技能 id 当初点则新题静默消失。三种都不报错，只是列表不对。
    """
    token = env.sessions.create(TASK_ID, user_id="u-1")["token"]
    page = _bank(env, token)
    ids = re.findall(r'action="/s/[^"]+/start/([^"]+)"', page)
    catalog = _catalog()
    assert len(ids) == len(set(ids)), "同一道题出现了两次"
    assert sorted(ids) == sorted(catalog), "题目列表与题库对不上（漏题或多题）"

    labels = dr.load_skill_labels()                       # 技能 id → 中文名
    boards = _boards(page)
    assert len(boards) == len({t["primary_skill_id"] for t in catalog.values()}), \
        "板块数与有题的知识点数不一致"
    for board in boards:
        head = re.search(r'<header class="board-head"><h2>([^<]+)</h2>', board)
        assert head, "板块没有标题"
        skill_id = {name: sid for sid, name in labels.items()}[head.group(1)]
        for tid, task in catalog.items():
            if task["primary_skill_id"] == skill_id:
                assert f'/start/{tid}"' in board, f"{tid} 没放进它自己的板块"
            else:
                assert f'/start/{tid}"' not in board, f"{tid} 跑进了别人的板块"


def test_the_bank_never_prints_a_machine_id(env):
    """页面上不许出现英文 id：技能 id、题单 id、task_id 一个都不能露。

    技能的翻中文已经由词表保证；**题单（family）没有词表**，是这一页新引入的
    一类机器码——不锁住的话，"order-report"这种串迟早会露在标题旁边。
    """
    token = env.sessions.create(TASK_ID, user_id="u-1")["token"]
    page = _bank(env, token)
    # **只看可见文字**：task_id 本来就在 `action="/s/.../start/<task_id>"` 里，
    # 那是地址不是文案（链接必须能定位到那道题）。机器码指的是"被人读到的英文 id"。
    text = re.sub(r"<[^>]+>", " ", page.split("</style>", 1)[-1])
    for machine in ("order-report", "retry-drill", "param-surface", "locate-drill",
                    "handover-drill", "multi_step_planning", "failure_retry",
                    "tool_param_validation", TASK_ID):
        assert machine not in text, f"页面出现了机器码 {machine}"
    # 每个已登记的族都要真有一个中文小标题（不是"登录了表却没用上"）
    for label in hosting.FAMILY_LABELS.values():
        assert label in page, f"题单小标题缺失：{label}"


def test_a_task_i_have_submitted_shows_my_result_and_the_others_do_not(env):
    """我交过的那道题要显示**我自己这一份**的分数，别的题不许跟着显示。

    "别人的数、别题的数串到这一行"是列表页最常见的错法，而且不报错。
    """
    token = _submit(env, "u-1", pages=1, content={"valid_count": 9})
    conn = env.conn()
    try:
        sid = conn.execute("SELECT submission_id FROM sessions WHERE token = ?",
                           (token,)).fetchone()["submission_id"]
        ratio = float(store.effective_ratio(conn, sid))
    finally:
        conn.close()
    assert ratio < 1.0, "这份卷是故意做错的，不该满分——否则下面测不到'做过'"

    page = _bank(env, token)
    rows = re.findall(r'<div class="prob">(.*?)</form></div>', page, flags=re.S)
    mine = [r for r in rows if f'/start/{TASK_ID}' in r]
    assert len(mine) == 1
    assert f"做过，这份 {ratio:.2f}" in mine[0], "我这道题的分数没显示在这一行"
    others = [r for r in rows if f'/start/{TASK_ID}' not in r]
    assert all("做过，这份" not in r for r in others), "分数串到别的题上了"
    # 这道题现在"手上没有没交卷的链接"，按钮该是"再做一遍"（带 redo），其余仍是"开始做"
    assert "再做一遍" in mine[0]
    assert f'/start/{TASK_ID}?redo=1"' in mine[0]
    assert all("开始做" in r for r in others)


def test_start_reuses_the_open_link_and_only_opens_a_new_one_after_submitting(env):
    """「开始做」的会话语义：同题未交卷就回原来那条，交过才开新的。

    为什么这条不能只测"点了能跳"：多开一条的代价不是多一个会话，而是
    **同一个人同一道题出现两条并行链接**——掌握度按人算、复习按人算，两条都做一半
    就变成两份互相不知道的过程记录。
    """
    def rows():
        conn = env.conn()
        try:
            return conn.execute(
                "SELECT token, task_id, submission_id FROM sessions WHERE user_id = 'u-1'"
            ).fetchall()
        finally:
            conn.close()

    token = env.sessions.create(TASK_ID, user_id="u-1")["token"]
    assert len(rows()) == 1

    status, _ = env.call("POST", f"/s/{token}/start/prm-001-page-ceiling-5")
    assert status == 303
    assert len(rows()) == 2, "第一次点「开始做」没有新开会话"
    fresh = [r for r in rows() if r["task_id"] == "prm-001-page-ceiling-5"]
    assert len(fresh) == 1

    # 还没交卷，再点一次：回到那一条，不许再多一条
    env.call("POST", f"/s/{token}/start/prm-001-page-ceiling-5")
    assert len(rows()) == 2, "同一道题还没交卷时，重复点又开了一条"

    # 把手上这条交掉，再点同一道题：这次该新开（"再做一遍"就是新的过程记录）
    for offset in (0,):
        env.sessions.call(token, "fetch_orders", {"offset": offset, "limit": 10})
    env.sessions.call(token, "write_report",
                      {"path": "/workspace/report.json",
                       "content": json.dumps({"valid_count": 9})})
    env.sessions.grade(token, env.submit)
    before = len(rows())
    # 2026-12-19：交过卷后「开始做」默认回到已交卷那条看记录，不再自动开空会话；
    # 只有明确「再做一遍」（redo=1）才新开一条。
    status, _ = env.call("POST", f"/s/{token}/start/{TASK_ID}")
    assert status == 303 and len(rows()) == before, "交过卷点开题目自动开了一条空会话"
    env.call("POST", f"/s/{token}/start/{TASK_ID}?redo=1")
    assert len(rows()) == before + 1, "明确「再做一遍」时没有开新会话"
    redo_row = [r for r in rows() if r["task_id"] == TASK_ID][-1]
    assert redo_row["submission_id"] is None
    assert redo_row["token"] != token

    # 未知题目：404，而且不许留下半条会话
    before = len(rows())
    status, _ = env.call("POST", f"/s/{token}/start/nope-999")
    assert status == 404
    assert len(rows()) == before


def test_starting_a_problem_is_not_something_a_get_can_do(env):
    """开题会建会话（改库），所以只能是 POST：GET 会被浏览器预抓、被聊天软件预览抓。

    这条与"复习项只走 POST"是同一条纪律，分开锁是因为它们在不同的 handler 里，
    一处改坏不会让另一处红。
    """
    token = env.sessions.create(TASK_ID, user_id="u-1")["token"]
    status, _ = env.call("GET", f"/s/{token}/start/prm-001-page-ceiling-5")
    assert status == 404, "GET 也能开题，等于链接被转发/预抓时替人开了一条"
