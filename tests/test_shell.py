"""外壳（左侧栏）与那一段脚本的判据（B-91）。

B-91 把红线**收窄**了：以前四页严格零脚本，现在允许"侧栏收起"那一段。
收窄必须有边界，否则下一次就会有人说"再加一段也不多"：

1. **离线导出的报告仍然严格零脚本**——那份文件要能断网双击打开，也要能被人审计；
2. **服务端页只许 `ui.SIDEBAR_SCRIPT` 这一段**：多写一段就红，不是"看着不多"；
3. 脚本**发不出任何请求**：不取外部资源、不 fetch / XHR / WebSocket / beacon；
4. 收起是真的：CSS 真的隐藏了侧栏与那一列，按钮的 `aria-*` 真的跟着变，
   `Ctrl+B` 真的绑上了，选择真的记住了（localStorage，取不到也不报错）。
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import hosting  # noqa: E402
from arena import report_html  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import ui  # noqa: E402
from arena.trace_pipeline import run_fixture  # noqa: E402

TASK_ID = "dbg-001-order-report"


@pytest.fixture(scope="module")
def task():
    return api.TaskRegistry(ROOT / "tasks").get(TASK_ID)


@pytest.fixture(scope="module")
def served(task):
    """一条真会话 + 一次真交卷，拿到"服务端渲染"的做题页与报告页。"""
    from arena import store

    db = Path(tempfile.mkdtemp()) / "shell.db"
    registry = api.TaskRegistry(ROOT / "tasks")
    api.bootstrap(db, registry)
    conn_factory = lambda: store.connect(db)  # noqa: E731
    sessions = hosting.SessionRegistry("tasks", conn_factory=conn_factory)
    submit = lambda payload: api.submit(payload, registry=registry,  # noqa: E731
                                       conn_factory=conn_factory)
    token = sessions.create(TASK_ID, user_id="u-shell")["token"]
    for offset in (0, 10, 10):
        sessions.call(token, "fetch_orders", {"offset": offset, "limit": 10})
    sessions.call(token, "write_report", {
        "path": "/workspace/report.json",
        "content": '{"valid_count": 17, "total_amount": 1837.99}',
    })
    report, _ = sessions.grade(token, submit)
    public = api.public_task(registry.get(TASK_ID), registry.items())
    session = {"token": token, "task_id": TASK_ID, "used": 3, "max_calls": 120,
               "user_id": "u-shell", "submission_id": None}
    root = f"/s/{token}"
    bank_conn = store.connect(db)
    try:
        bank = hosting.problems_of(bank_conn, "u-shell", catalog=registry.items())
    finally:
        bank_conn.close()
    return {
        "landing": hosting.render_landing(session, public, "http://127.0.0.1:8080"),
        "problems": hosting.render_problems_page("u-shell", bank, root=root),
        "report": report_html.render_html(report, task_title="标题", task=None,
                                          nav=ui.sidebar(root, "report")),
        "exported": report_html.render_html(report, task_title="标题", task=None),
        "progress": hosting.render_mastery_page("u-shell", [], root=root),
        "review": hosting.render_review_page("u-shell", {}, root=root),
        "guide": hosting.render_guide_page(root=root),
    }


# ── 1. 导出版仍然零脚本 ──────────────────────────────────────────────────

def test_the_exported_report_still_has_no_script(served):
    """离线导出那份要能断网双击打开——它没有侧栏，也就不该有那段脚本。"""
    page = served["exported"]
    # 只看 `</style>` 之后的正文：样式表里留着收起状态的规则（那是全站共享的一份），
    # 但导出版**没有 body[data-side] 这个属性**，也没有那段脚本，规则就永远不会生效。
    body = page.split("</style>", 1)[-1]
    assert "<script" not in body.lower()
    assert '<aside class="side"' not in body, "导出版里不该有侧栏"
    assert "data-side=" not in body, "导出版里不该有收起/展开的状态开关"


# ── 2. 服务端页只许那一段 ────────────────────────────────────────────────

@pytest.mark.parametrize("key", ["landing", "report", "progress", "review", "guide",
                              "problems"])
def test_served_pages_carry_exactly_the_sidebar_script(served, key):
    """六页都只许这一段：不是"少于两段"，是"内容必须等于那个常量"。"""
    page = served[key]
    scripts = re.findall(r"<script>(.*?)</script>", page, flags=re.S)
    assert len(scripts) == 1, f"{key} 有 {len(scripts)} 段内联脚本"
    expected = re.search(r"<script>(.*?)</script>", ui.SIDEBAR_SCRIPT, flags=re.S).group(1).strip()
    assert scripts[0].strip() == expected, f"{key} 的脚本不是侧栏那一段"
    assert page.count("<script") == 1, f"{key} 还有别的 <script"


# ── 3. 脚本发不出请求 ────────────────────────────────────────────────────

def test_the_script_cannot_reach_the_network():
    """不取资源、不发请求：`src=` / `href=` / fetch / XHR / WebSocket / beacon / eval 一个都不许有。

    这不是洁癖：这段脚本会跟着"学生自己的链接"一起发出去，一旦能发请求，
    它就成了一个能往外送 token 的东西——而 token 就在 URL 里。
    """
    body = ui.SIDEBAR_SCRIPT
    for banned in ("src=", "href=", "fetch(", "XMLHttpRequest", "WebSocket",
                   "sendBeacon", "import(", "eval(", "Function(", "document.write"):
        assert banned not in body, f"侧栏脚本里出现了 {banned!r}"
    assert "http://" not in body and "https://" not in body


# ── 4. 收起是真的 ────────────────────────────────────────────────────────

def test_ctrl_b_toggles_the_sidebar():
    body = ui.SIDEBAR_SCRIPT
    assert "ctrlKey" in body and 'e.key === "b"' in body and 'e.key === "B"' in body
    assert "preventDefault" in body, "不拦浏览器默认行为，Ctrl+B 会同时触发别的功能"
    assert "addEventListener(\"keydown\"" in body


def test_the_toggle_buttons_describe_what_they_control(served):
    """两个按钮（收起 / 展开）各自是 button，且 `aria-controls` 指向同一个侧栏。"""
    page = served["landing"]
    for element_id in ("side-toggle", "side-open"):
        m = re.search(rf'<button[^>]*id="{element_id}"[^>]*>', page)
        assert m, f"没有 {element_id} 按钮"
        tag = m.group(0)
        assert 'type="button"' in tag, "按钮没有 type，表单里会变成提交按钮"
        assert 'aria-controls="side"' in tag
        assert "aria-expanded=" in tag
    assert '<aside class="side" id="side">' in page


def test_collapsed_state_really_hides_the_column(served):
    """收起不只是把字藏起来：那一列要真的消失，主区要占满。"""
    css = served["landing"].split("<style>", 1)[1].split("</style>", 1)[0]
    assert 'body[data-side="off"] .side { display: none; }' in css
    assert 'body[data-side="off"] .shell { grid-template-columns: minmax(0, 1fr); }' in css
    # 按钮要等脚本跑起来才出现：没脚本的浏览器里不该有个点了没反应的按钮
    assert "html.js .side-toggle { display: inline-block; }" in css


def test_the_choice_is_remembered_locally_and_safely():
    body = ui.SIDEBAR_SCRIPT
    assert 'localStorage.getItem(KEY)' in body and "localStorage.setItem" in body
    assert "try {" in body, "localStorage 在隐私模式下会抛异常，不包 try 会让整段脚本死掉"
    assert 'var KEY = "arena.side"' in body


# ── 5. 配色切换（B-95） ─────────────────────────────────────────────────

def test_the_theme_switch_exists_and_stays_offline(served):
    """两套皮肤 + 一个切换按钮，而且仍然一个请求都发不出去。

    **两套变量都要真的定义**：只写 `data-theme` 不写第二套值，点了什么都不会变——
    那种"开关装好了但没接线"的做法在这仓里出现过，判据得盯着值本身，
    不能只盯 `aria-pressed` 有没有翻。
    """
    body = ui.SIDEBAR_SCRIPT
    assert "arena.theme" in body and "data-theme" in body
    assert "localStorage.getItem(TKEY)" in body and "localStorage.setItem(TKEY" in body
    # 取不到就回蓝白：不许留一个"没选过所以没配色"的空档
    assert '"blue"' in body and '"pink"' in body

    tokens = ui.TOKENS
    # 用带 `{` 的整行当初点：`TOKENS` 的注释里也提到了这个选择器名，
    # 只按选择器切会把注释和上半段一起当成"粉白皮肤"，然后判出各种假红。
    marker = ':root[data-theme="pink"] {'
    assert marker in tokens, "粉白皮肤没定义"
    pink = tokens.split(marker, 1)[1]
    for var in ("--bg", "--brand", "--ink", "--card", "--line-soft"):
        assert var in pink, f"粉白皮肤缺 {var}"
    # 四态色**故意不跟着换**：它们表达"判过了 / 没判 / 为什么没判"，
    # 换个皮肤把"失败"染成粉色，失败就读不出来了。灰度打印也要仍分得开。
    for var in ("--ok-bg", "--ok-ink", "--bad-bg", "--bad-ink",
                "--blocked-bg", "--unscored-bg"):
        assert var not in pink, f"{var} 跟着皮肤变了"


def test_the_theme_button_is_announced_and_hidden_without_script(served):
    """按钮要能被读屏软件说清状态（aria-pressed），且没脚本时不出现。"""
    page = served["landing"]
    m = re.search(r'<button[^>]*id="theme-toggle"[^>]*>', page)
    assert m, "没有换配色按钮"
    tag = m.group(0)
    assert 'type="button"' in tag, "按钮没有 type，表单里会变成提交按钮"
    assert 'aria-pressed="false"' in tag, "读屏软件听不出当前是哪套配色"
    # aria-pressed 只给出 true/false，读屏念"已按下"并不知道那等于"现在是粉白"；
    # 可读名要自己带状态（外评 T6）。title 不保证被播报，不能当唯一通道。
    assert 'aria-label="换配色，当前蓝白"' in tag, "可读名没带当前配色"
    assert 'aria-label", "换配色，当前"' in ui.SIDEBAR_SCRIPT, "切换后没跟着改可读名"
    css = page.split("<style>", 1)[1].split("</style>", 1)[0]
    assert "html.js .theme-toggle { display: inline-block; }" in css, \
        "没脚本的浏览器里会给一个点了没反应的按钮"
