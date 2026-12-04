"""报告页 L0 + L1 的判据（前端简报 v1.1 §3.1 / §2）。

L0 = 摘要条（总判定 + 四态计数 + 题号与时间）
L1 = 断言分组（失败置顶 → 两种"没判" → 通过，通过默认收起）

**全部用真实夹具**，不手写假报告：手写的那份迟早会和 `run_fixture` 的产出漂开，
而漂开之后测试仍然绿（简报 §5.3.4 的"数据契约先行"就是这个意思）。
"""

from __future__ import annotations

import re

import pytest

from arena import report_html
from arena.trace_pipeline import run_fixture

GROUPS = re.compile(
    r'<details class="group"( open)?>\s*<summary>([^<]+)</summary>(.*?)</details>', re.S
)


def _groups(page: str) -> list[tuple[str, bool, int]]:
    return [
        (m.group(2), bool(m.group(1)), m.group(3).count('class="card"'))
        for m in GROUPS.finditer(page)
    ]


def _verdict_of(page: str) -> str:
    m = re.search(r'class="verdict [\w-]+">([^<]+)<', page)
    assert m, "摘要条里没有总判定徽标"
    return m.group(1)


# ── L0：一屏先说结论 ─────────────────────────────────────────────────────

@pytest.mark.parametrize("fixture,expected", [
    ("raw-perfect", "全过"),
    ("raw-fake-retry", "有缺陷"),
    ("raw-no-file", "硬性要求没过"),
    ("raw-no-trace", "没判出来"),
])
def test_verdict_says_the_same_thing_the_states_do(fixture, expected):
    """总判定不能和四态计数打架：四种输入各对应一种结论。

    "没判出来"与"有缺陷"必须分开——前者是我们（或他）没给出足够证据，
    把它写成"有缺陷"就是替学习者认了一个没发生的失败。
    """
    assert _verdict_of(report_html.render_html(run_fixture(fixture))) == expected


def test_summary_carries_task_id_and_time():
    """题号与提交时间要在摘要里：同一道题会被交很多次，没有时间就分不清是哪一份。"""
    page = report_html.render_html(
        run_fixture("raw-fake-retry"), task_id="dbg-001-order-report"
    )
    sub = page.split('<p class="sub">', 1)[1].split("</p>", 1)[0]
    assert "dbg-001-order-report" in sub
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", sub), "摘要里没有提交时间"


def test_summary_counts_match_the_four_states():
    """计数条不能漏态：出现过的状态必须有计数，且合计等于断言总数。"""
    report = run_fixture("raw-no-file")
    page = report_html.render_html(report)
    chips = re.findall(r'<span class="chip">(通过|没过|没法判定|没算分) (\d+) 项</span>', page)
    counted = sum(int(n) for _, n in chips)
    assert counted == len(report["assertions"]), "计数与断言条数对不上"


# ── L1：失败置顶、通过收起 ───────────────────────────────────────────────

def test_failures_come_first_and_passes_are_collapsed():
    """顺序与折叠是这一层唯一的两个决定，必须同时成立。"""
    groups = _groups(report_html.render_html(run_fixture("raw-fake-retry")))
    labels = [g[0] for g in groups]
    assert labels[0].startswith("没过"), f"失败没有置顶：{labels}"
    assert labels[-1].startswith("通过"), f"通过组不在最后：{labels}"
    assert groups[-1][1] is False, "通过组必须默认收起"


def test_two_kinds_of_not_judged_are_both_open_and_separate():
    """两种"没判"各自成组、都展开——它们不是失败，但都需要被看见。"""
    groups = _groups(report_html.render_html(run_fixture("raw-no-file")))
    labels = [g[0] for g in groups]
    assert any(l.startswith("没法判定") for l in labels), labels
    assert any(l.startswith("没过") for l in labels), labels
    for label, opened, _ in groups:
        if label.startswith("通过"):
            assert opened is False
        else:
            assert opened is True, f"{label} 默认收起了——那不是可折叠的内容"


def test_all_pass_expands_the_only_group():
    """全过时通过组要展开：那时没有噪音要压，收起来等于让人多点一次才看到结论。"""
    groups = _groups(report_html.render_html(run_fixture("raw-perfect")))
    assert len(groups) == 1
    label, opened, cards = groups[0]
    assert label.startswith("通过") and opened is True
    assert cards >= 1


def test_group_counts_match_the_cards_inside():
    """标题里的"几项"必须等于组内卡片数——数错了比不写更糟。"""
    for fixture in ("raw-perfect", "raw-fake-retry", "raw-no-file", "raw-no-trace"):
        for label, _, cards in _groups(report_html.render_html(run_fixture(fixture))):
            expected = int(re.search(r"(\d+) 项", label).group(1))
            assert cards == expected, f"{fixture}: 「{label}」里实际 {cards} 张卡"


def test_unknown_state_is_not_silently_dropped():
    """出现没见过的状态时，宁可单列一组，也不能让它从页面上消失。"""
    report = run_fixture("raw-fake-retry")
    report["assertions"] = [dict(a) for a in report["assertions"]]
    report["assertions"][0]["state"] = "weird_state"
    page = report_html.render_html(report)
    total = sum(cards for _, _, cards in _groups(page))
    assert total == len(report["assertions"]), "有断言被静默丢了"


# ── 版心 ─────────────────────────────────────────────────────────────────

def test_report_page_is_single_column_and_wider():
    """单栏 1080：宽是为了让"期望 vs 实际"面贴面，不是为了把整页塞成双栏。

    原来这条写的是「CSS 里不出现 `grid-template-columns`」——那是个代理判据，
    L2 给对照块加了两栏之后它必然红。红的是判据，不是代码：断言卡内的两栏正是
    L1 留宽度的目的。真正要守的是**页面容器不分栏**，所以改成"允许分栏的规则只有
    对照块这一条"，谁把 `main` 或 `body` 改成 grid 都会红在这里。
    """
    page = report_html.render_html(run_fixture("raw-perfect"))
    css = page.split("<style>", 1)[1].split("</style>", 1)[0]
    assert "main{--measure:1080px;}" in css.replace(" ", "")
    # 去注释、去 @media 外壳再解析，否则注释和内层规则的选择器会粘在一起
    flat = re.sub(r"@media[^{]*\{", "", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
    columns = [sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", flat)
               if "grid-template-columns" in body]
    assert columns and set(columns) == {".cmp"}, \
        f"只有对照块可以分栏，这些规则也分了：{columns}"
    assert len(columns) == 2, "对照块应有两条：默认两栏 + 窄屏一栏"
