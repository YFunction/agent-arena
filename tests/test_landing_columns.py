"""做题页的版式判据：**主区从上到下五个分块 + 左侧栏**（B-90，接替 B-86 的三栏）。

这一屏要回答的问题是「我现在该干什么」，所以块的顺序本身就是判据：
**先读题面 → 交给助手 → 看工具 → 交卷 → 知道会被怎么判**。
窄屏与宽屏是同一个顺序（没有另一套布局），因为主区本来就是单列。

四条边界：

1. **五块在，且顺序对**（不是"页面上有五个 div"，是"五个 `.block` 按 1..5 排"）。
2. **每块只装一件事**：贴给助手的那段不能与工具表混在一块，交卷入口必须自己在第 4 块。
3. **已交卷的回访页不出这五块**：那一屏要回答"我上次怎么样"。
4. **分栏只允许外壳一处**：`.shell`（左栏 + 主区）在共享层，做题页自己的样式
   不许再 `grid-template-columns`——否则换个布局又得三页一起改。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import hosting  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import ui  # noqa: E402

TASK_ID = "dbg-001-order-report"


@pytest.fixture(scope="module")
def rendered():
    """真任务、真白名单、真渲染——不用手写假题面（假题面会让"不泄露"这条永远绿）。"""
    registry = api.TaskRegistry(ROOT / "tasks")
    task = registry.get(TASK_ID)
    public = api.public_task(task, registry.items())
    session = {"token": "t" * 43, "task_id": TASK_ID, "used": 3, "max_calls": 40,
               "user_id": "u-1", "submission_id": None}
    return {
        "page": hosting.render_landing(session, public, "http://127.0.0.1:8080"),
        "public": public,
        "task": task,
        "session": session,
    }


def _blocks(page: str) -> list[str]:
    stack = page.split('<div class="stack">', 1)[1].split("</main>", 1)[0]
    return re.findall(r'<section class="block">(.*?)</section>', stack, flags=re.S)


def _title(block: str) -> tuple[str, str]:
    m = re.search(r'<span class="num">(\d)</span>([^<]*)</h2>', block)
    assert m, f"块标题没有序号徽章：{block[:80]}"
    return m.group(1), m.group(2)


# ── 1. 五块在，顺序对 ────────────────────────────────────────────────────

def test_five_blocks_in_reading_order(rendered):
    """读题 → 交给助手 → 看工具 → 交卷 → 判分预告。顺序错了这一屏就在教人先看规则。"""
    blocks = _blocks(rendered["page"])
    assert len(blocks) == 5, f"应有五块，实际 {len(blocks)}"
    assert [_title(b) for b in blocks] == [
        ("1", "题面"), ("2", "把这段交给你的 AI"), ("3", "这道题有哪些工具"),
        ("4", "交卷"), ("5", "判分预告"),
    ]


def test_the_scenario_block_keeps_its_line_breaks(rendered):
    """题面的 1/2/3 步是作者写的结构；压成一段就成了"一坨要求"。"""
    body = _blocks(rendered["page"])[0]
    paragraphs = re.findall(r"<p>(.*?)</p>", body, flags=re.S)
    assert len(paragraphs) >= 4, f"题面只剩 {len(paragraphs)} 段，换行被压掉了"
    assert any("分页拉取" in p for p in paragraphs)
    assert any("write_report" in p for p in paragraphs)


def test_the_paste_block_carries_the_text_the_address_and_the_counter(rendered):
    """第 2 块是"交给助手"：可贴的那段 + 地址前缀 + 已用次数，一样不能少。"""
    block = _blocks(rendered["page"])[1]
    token = rendered["session"]["token"]
    assert "<pre>" in block, "没有可复制的那段话"
    assert f"/s/{token}/tools/" in block, "没有完整前缀"
    assert "已调用 3 次" in block, "没有已用次数（他不知道自己还能调几次）"
    # 这一段是**给助手看的**：它必须自足（题面也在里面），不许只给半句
    assert "题面" in block and "fetch_orders" in block


def test_the_tool_table_is_its_own_block(rendered):
    """工具表不许跟可贴的那段挤在一块：一个是"复制这段"，一个是"查参数"。"""
    block = _blocks(rendered["page"])[2]
    assert "<table>" in block
    assert "<pre>" not in block, "工具表与可贴的那段混在同一块里"
    assert "fetch_orders" in block and "write_report" in block, "工具清单不全"


def test_the_submit_entry_has_its_own_block(rendered):
    """交卷是**动作**，要自己占一块——埋在一堆说明里，人就找不到它。"""
    block = _blocks(rendered["page"])[3]
    token = rendered["session"]["token"]
    assert f"/s/{token}/submit" in block
    assert '<a class="cta"' in block, "交卷入口不是按钮"


# ── 2. 判分预告不泄题 ────────────────────────────────────────────────────

def test_the_preview_lists_every_judged_type_once(rendered):
    """五种断言类型各一行，不多不少——它是"会被判什么"的清单，不是分数表。"""
    judges = rendered["public"]["judges"]
    assert judges == api.judged_areas(rendered["task"])
    assert len(judges) == 5, judges
    assert len(set(judges)) == 5, "同一句话出现了两次"
    preview = _blocks(rendered["page"])[4]
    for text in judges:
        assert f"<li>{text}</li>" in preview


def test_the_preview_never_leaks_the_answer_or_the_machine_names(rendered):
    """期望值、断言 id、权重、故障配置——一个都不许出现。

    这不是"看着不像"：上面每一条都是从真 YAML 里取的答案面。
    """
    page = rendered["page"]
    task = rendered["task"]
    expected = str((task["rubric_credit"][0].get("expected") or {}).get("total_amount"))
    for leaked in ("1837.99", expected, "rubric", "fault_injection",
                   "R1_file_exists", "R2_report_correct", "R5_clean_exit",
                   "weight: 2", "offset_covers", "disqualified"):
        assert leaked not in page, f"做题页泄露了 {leaked!r}"


def test_a_task_without_publishable_preview_says_so_instead_of_an_empty_list(rendered):
    """没有可公开的条目时不许留空 `<ul>`：空列表会被读成"这题不判"。"""
    public = dict(rendered["public"], judges=[])
    page = hosting.render_landing(rendered["session"], public, "http://127.0.0.1:8080")
    preview = _blocks(page)[4]
    assert "<ul></ul>" not in preview
    assert "没有可公开的说明" in preview, "既不能说'不判'，也不能把空盒子摆给人看"


def test_a_task_with_no_rubric_gets_an_empty_preview_not_a_fake_line(rendered):
    """认不出的类型要跳过，不退回英文 id——印一个报告里对不上的说法比少一行更糟。"""
    assert api.judged_areas({"rubric_gate": [{"type": "who_knows"}],
                             "rubric_credit": []}) == []
    # 同一类型出现两次只留一行
    twice = {"rubric_gate": [{"type": "file_exists"}],
             "rubric_credit": [{"type": "file_exists"}, {"type": "json_field_equals"}]}
    assert api.judged_areas(twice) == [api.JUDGED_AREAS["file_exists"],
                                       api.JUDGED_AREAS["json_field_equals"]]


# ── 3. 回访页不出这五块 ──────────────────────────────────────────────────

def test_the_revisited_page_has_no_five_blocks(rendered):
    """交过卷的人要先看到结果：五块全是"你还没做"的内容，摆上去就是让他重读说明。"""
    session = dict(rendered["session"], submission_id="sub-1")
    page = hosting.render_landing(session, rendered["public"], "http://127.0.0.1:8080",
                                  report_url=f"/s/{session['token']}/report")
    assert '<div class="stack">' not in page
    assert "打开我的报告" in page


# ── 4. 分栏只允许外壳一处 ────────────────────────────────────────────────

def test_only_the_shell_declares_columns():
    """`.shell`（侧栏 + 主区）住在共享层；做题页自己的样式不再分栏。

    判据盯的是**规则住在哪**：外壳是四页共用的结构，只该有一份；
    做题页若又写一套列数，下一屏改布局就得同时改两处。
    """
    assert ".shell" in ui.STYLE and "grid-template-columns" in ui.STYLE
    assert "grid-template-columns" not in hosting._LANDING_CSS, \
        "做题页自己又分栏了——外壳已经在共享层做了这件事"
    assert ".cols" not in hosting._LANDING_CSS and ".cols" not in ui.STYLE


def test_narrow_screens_put_the_sidebar_on_top(rendered):
    """窄屏没有抽屉（零脚本），左栏落成顶部一条：字号与点击区都不缩。

    用户原话"顶部的太小、不方便"——所以窄屏那条不是"回到原来的小链接"，
    链接的 padding 仍是 8px 14px，字号仍是 15px。
    """
    css = rendered["page"].split("<style>", 1)[1].split("</style>", 1)[0]
    # 取整个 media 块（到独占一行的 `}` 为止）：`[^}]*` 会停在第一个内层规则的 `}` 上
    narrow = re.search(r"@media \(max-width: 1000px\)\s*\{(.*?)\n\}", css, flags=re.S)
    assert narrow, "没有窄屏规则"
    body = narrow.group(1)
    assert "grid-template-columns: 1fr" in body, "窄屏没有落成一栏"
    assert ".nav { flex-direction: row" in body, "窄屏左栏没有落成横向条"
    assert "padding: 8px 14px" in body, "窄屏链接被缩小了——这正是用户嫌的那个问题"
