"""报告页 L2：期望 vs 实际。

全部对着真实夹具跑——手写假报告会把设计者忘了的东西（`observed` 是 None、
`statuses` 与 `offsets` 不等长）全绕过去，那正是这些判据要拦的。

三条边界写成判据：只给失败画 / 通过的与没判的不画 / 只渲染我们知道含义的字段。
"""

import pytest

from arena import report_html, ui
from arena.trace_pipeline import run_fixture

FIXTURES = ("raw-perfect", "raw-fake-retry", "raw-no-file", "raw-no-trace", "raw-empty")


def _page(name: str) -> str:
    return report_html.render_html(run_fixture(name), task_id=name)


def test_field_level_failure_shows_which_field_is_off():
    """R2 这类"字段比对"失败：逐字段一张表，差异行标在实际那一格。"""
    page = _page("raw-fake-retry")
    assert '<table class="diffs">' in page
    assert "有效条数" in page and "合计金额" in page, "字段名没走 display_labels"
    assert "1837.99" in page and "861.24" in page
    assert page.count('class="off"') >= 2, "两个字段都没对上，两行都该标"


def test_missing_file_is_described_in_words():
    """`exists: false` 这种要变成话；把 JSON 摊开等于让学生读 schema。"""
    page = _page("raw-no-file")
    assert "文件在，而且不是空的" in page
    assert "没有这个文件" in page
    assert "non_empty" not in page and '"exists"' not in page


def test_repeated_call_is_compressed_into_one_sentence():
    """同一处调两次要压成一句，不能把"调 X（要翻到第 10 条）"读两遍。"""
    page = _page("raw-fake-retry")
    assert "共 2 次：第一次失败（500），第二次成功" in page
    assert page.count("调 fetch_orders（这次要能翻到第 10 条）") == 1, "期望句重复了"


def test_never_called_says_it_in_three_words():
    page = _page("raw-empty")
    assert "一次都没调" in page


def test_passing_cards_carry_no_comparison():
    """全过时五张卡各带一张对照表 = 噪音；L1 已经把通过组折起来了。"""
    page = _page("raw-perfect")
    assert 'class="cmp"' not in page
    assert '<table class="diffs">' not in page


def test_undecided_cards_carry_no_comparison():
    """`unscored` 但 `observed` 有值（0 次调用、0 处不合规）时，画对照等于替它宣布通过。"""
    page = _page("raw-empty")
    assert "0 次调用，0 处不合规" not in page


def test_nothing_measured_means_no_comparison_at_all():
    """整份没采到东西（trace 缺失）时页面一个对照块都不该有。"""
    page = _page("raw-no-trace")
    assert 'class="cmp"' not in page
    assert '<table class="diffs">' not in page


@pytest.mark.parametrize("name", FIXTURES)
def test_author_notes_and_internal_ids_never_reach_the_page(name):
    """`evidence` 里混着给作者看的东西：R3 的 `note`（为什么用 offset_covers）、
    blocked 的 `blocked_by`（断言 id）。这些一个都不许出现在学生眼前。"""
    page = _page(name)
    for token in ("params_match", "offset_covers", "filter_expr", "blocked_by",
                  "allow_interleaved", "same_tool", "R1_file_exists", "R5_clean_exit",
                  "R3_retry_evidence", "BLOCKED", "UNSCORED"):
        assert token not in page, f"{name} 页面里漏出了内部记号：{token}"


def test_tolerance_within_limit_is_not_marked_off():
    """判据给了容差就按容差比：容差之内不算差异，否则页面在替判据说反话。"""
    assertion = {
        "state": "fail",
        "type": "json_field_equals",
        "evidence": {
            "observed": {},
            "expected": {},
            "extra": {"diffs": [
                {"field": "total_amount", "expected": 100.0, "actual": 100.005, "tolerance": 0.01},
                {"field": "total_amount", "expected": 100.0, "actual": 100.05, "tolerance": 0.01},
            ]},
        },
    }
    html = report_html._compare_block(assertion, {"total_amount": "合计金额"})
    assert html.count('class="off"') == 1, "容差内那一行不该标红"


def test_the_two_columns_are_side_by_side_and_collapse_only_on_narrow_screens():
    """并排是硬要求：上下堆叠时人得来回扫行，对照就失效了。"""
    report_css = ui.REPORT
    assert "grid-template-columns: 1fr 1fr" in report_css
    assert "@media (max-width: 640px)" in report_css
    # 报告页整体仍是单栏：容器上不许出现 grid/flex 分栏，那会把整页拆成两列
    assert "main { display: grid" not in ui.BASE
