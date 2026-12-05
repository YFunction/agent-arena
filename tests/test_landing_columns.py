"""做题页三栏的判据（前端订单第 4 步 / B-86）。

这一屏要回答的问题是「我现在该干什么」，所以三栏的顺序本身就是判据：
**先读题面，再动手，最后知道会被怎么判**。窄屏落成一栏时顺序不变——列数变、顺序不变，
否则手机上先看到的是"判分预告"，人在还不知道题目是什么的时候先读到规则。

四条边界：

1. **三栏在，且顺序对**（不是"页面上有三个 div"，是"三个 section 按 A/B/C 排"）。
2. **判分预告不泄题**：只说类型级的维度，不出现期望值、断言 id、权重、故障配置。
   这条是 `public_task` 白名单的延伸——白名单漏一个字段就是一次泄露，所以单独钉。
3. **已交卷的回访页不分栏**：那一屏要回答的是"我上次怎么样"，三栏（题面/工具/预告）
   全是"你还没做"时的内容，摆上去等于让他重读一遍说明。
4. **分栏不许进共享层**：报告页必须单栏（`tests/test_report_layout.py` 那条），
   一旦把 `.cols` 挪进 `ui.py`，两页会一起分栏——所以这里盯的是"规则只在这一页的样式里"。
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


def _sections(page: str) -> list[str]:
    cols = page.split('<div class="cols">', 1)[1].split("</main>", 1)[0]
    return re.findall(r"<section>(.*?)</section>", cols, flags=re.S)


# ── 1. 三栏在，顺序对 ────────────────────────────────────────────────────

def test_three_columns_in_reading_order(rendered):
    """题面 → 工具与提交 → 判分预告。顺序错了这一屏就在教人先看规则。

    判的是「序号 + 标题」两样：序号告诉人这是第几步，标题告诉人这一步是什么。
    以前这里比对整串"① 题面"——序号是字符，跟正文一样大，读不出层级（B-89 改成了徽章）。
    """
    sections = _sections(rendered["page"])
    assert len(sections) == 3, f"应有三栏，实际 {len(sections)}"
    pair = []
    for s in sections:
        m = re.search(r'<span class="num">(\d)</span>([^<]*)</h2>', s)
        assert m, f"栏标题没有序号徽章：{s[:80]}"
        pair.append((m.group(1), m.group(2)))
    assert pair == [("1", "题面"), ("2", "工具与提交"), ("3", "判分预告")], pair


def test_the_scenario_column_keeps_its_line_breaks(rendered):
    """题面的 1/2/3 步是作者写的结构；压成一段就成了"一坨要求"。"""
    body = _sections(rendered["page"])[0]
    paragraphs = re.findall(r"<p>(.*?)</p>", body, flags=re.S)
    assert len(paragraphs) >= 4, f"题面只剩 {len(paragraphs)} 段，换行被压掉了"
    assert any("分页拉取" in p for p in paragraphs)
    assert any("write_report" in p for p in paragraphs)


def test_the_middle_column_carries_the_paste_block_and_the_submit_entry(rendered):
    """中栏是"动手"那一栏：可贴的那段、地址前缀、已用次数、交卷入口，一样不能少。"""
    middle = _sections(rendered["page"])[1]
    token = rendered["session"]["token"]
    assert "<pre>" in middle, "没有可复制的那段话"
    assert f"/s/{token}/tools/" in middle, "没有完整前缀"
    assert "已调用 3 次" in middle, "没有已用次数（他不知道自己还能调几次）"
    assert f"/s/{token}/submit" in middle, "没有交卷入口"
    assert "fetch_orders" in middle and "write_report" in middle, "工具清单不全"


def test_the_middle_column_is_split_into_labelled_sections(rendered):
    """中栏必须分成小节，而不是"黑块 → 前缀 → 次数 → 标题 → 表格 → 按钮"一路平铺。

    判据盯的是**结构**（三个 `h3` 小节各自带标题），不是某一句话的措辞：
    措辞会改，平铺与分层的区别不会。
    """
    middle = _sections(rendered["page"])[1]
    subs = re.findall(r'<div class="sec"><h3>([^<]+)</h3>', middle)
    assert subs == ["把这段贴给你的助手", "这道题有哪些工具", "做完交卷"], subs
    # 每个小节是独立的一块：可贴的那段必须落在第一块里，不能跟后面的工具表挤成一块
    first_block = middle.split('<div class="sec">')[1].split('<div class="sec">')[0]
    assert "<pre>" in first_block, "可贴的那段没有落在第一小节里"


def test_the_right_column_separates_the_judged_items_from_the_recording_note(rendered):
    """"判的是哪几件事"与"我们记了什么"是两件事，分成两块说；混成一段就成一坨。"""
    right = _sections(rendered["page"])[2]
    subs = re.findall(r'<div class="sec"><h3>([^<]+)</h3>', right)
    assert subs == ["只看这几件事", "关于记录"], subs


# ── 2. 判分预告不泄题 ────────────────────────────────────────────────────

def test_the_preview_lists_every_judged_type_once(rendered):
    """五种断言类型各一行，不多不少——它是"会被判什么"的清单，不是分数表。"""
    judges = rendered["public"]["judges"]
    assert judges == api.judged_areas(rendered["task"])
    assert len(judges) == 5, judges
    assert len(set(judges)) == 5, "同一句话出现了两次"
    right = _sections(rendered["page"])[2]
    for text in judges:
        assert f"<li>{text}</li>" in right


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
    right = _sections(page)[2]
    assert "<ul></ul>" not in right
    assert "没有可公开的说明" in right, "既不能说'不判'，也不能把空盒子摆给人看"


def test_a_task_with_no_rubric_gets_an_empty_preview_not_a_fake_line(rendered):
    """认不出的类型要跳过，不退回英文 id——印一个报告里对不上的说法比少一行更糟。"""
    assert api.judged_areas({"rubric_gate": [{"type": "who_knows"}],
                             "rubric_credit": []}) == []
    # 同一类型出现两次只留一行
    twice = {"rubric_gate": [{"type": "file_exists"}],
             "rubric_credit": [{"type": "file_exists"}, {"type": "json_field_equals"}]}
    assert api.judged_areas(twice) == [api.JUDGED_AREAS["file_exists"],
                                       api.JUDGED_AREAS["json_field_equals"]]


# ── 3. 回访页不分栏 ──────────────────────────────────────────────────────

def test_the_revisited_page_has_no_three_columns(rendered):
    """交过卷的人要先看到结果：三栏全是"你还没做"的内容，摆上去就是让他重读说明。"""
    session = dict(rendered["session"], submission_id="sub-1")
    page = hosting.render_landing(session, rendered["public"], "http://127.0.0.1:8080",
                                  report_url=f"/s/{session['token']}/report")
    assert '<div class="cols">' not in page
    assert "打开我的报告" in page


# ── 4. 分栏只属于这一页 ──────────────────────────────────────────────────

def test_the_columns_rule_lives_in_the_landing_page_not_the_shared_layer():
    """`.cols` 只许住在做题页：报告页必须单栏（"期望 vs 实际"要面贴面）。

    判据盯的是**规则住在哪个文件**，不是"能不能分栏"——共享层里其实已经有一条分栏
    （`.cmp`，报告页的对照块，`test_report_page_is_single_column_and_wider` 明确放行它）。
    所以这里不能拿"共享层没有 grid"当判据（那是代理判据，本来就假）；
    真正要守的是**页面容器不分栏**：`.cols` 一进共享层，七个页面会一起变，而报告页那条判据
    到那时才红——红在错的层，人就会去改报告页。
    """
    assert ".cols" not in ui.STYLE, "页面容器的分栏进了共享层，报告页会被它顶成三栏"
    assert ".cols" in hosting._LANDING_CSS
    assert "grid-template-columns" in hosting._LANDING_CSS


def test_narrow_screens_fall_back_to_one_column(rendered):
    """窄屏一栏，且**顺序不变**：`@media` 只改列数，不改 DOM 顺序。"""
    css = rendered["page"].split("<style>", 1)[1].split("</style>", 1)[0]
    narrow = re.search(r"@media \(max-width: 1000px\)\s*\{([^}]*)\}", css)
    assert narrow and "grid-template-columns: 1fr" in narrow.group(1), \
        "窄屏没有回落成一栏——手机上三栏会挤成竖排残片"
    # 顺序靠 DOM，不靠 CSS 的 order（后者在无脚本环境下最难查）
    assert "order:" not in hosting._LANDING_CSS
