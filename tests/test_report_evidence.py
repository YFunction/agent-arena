"""报告页 L3：证据折叠。

两条口径要钉死：
1. **默认收起**，页底那份完整过程不再默认铺开（它长，而且大多数时候只需要看被判失败的那几次）；
2. 卡内那份**只含这一项看的那几次调用**，筛选依据是"按工具名"，不是"判据匹配上的那几次"
   ——后者要复刻评测器的匹配逻辑，一旦漂移，页面会指着错误的调用说"就是这次"。
"""

import re

import pytest

from arena import report_html
from arena.trace_pipeline import run_fixture

FIXTURES = ("raw-perfect", "raw-fake-retry", "raw-no-file", "raw-no-trace", "raw-empty")


def _page(name: str) -> str:
    return report_html.render_html(run_fixture(name), task_id=name)


@pytest.mark.parametrize("name,total", [("raw-perfect", 5), ("raw-fake-retry", 4)])
def test_the_full_trace_is_collapsed_and_says_how_many_calls(name, total):
    page = _page(name)
    assert f'<details class="evd"><summary>共 {total} 次调用' in page, "页底过程没有默认收起"
    # 收起 = 没有 open 属性；有 open 就等于没折
    assert f'<details class="evd" open><summary>共 {total} 次调用' not in page


def test_a_failed_call_assertion_embeds_only_its_own_calls():
    """R3 判失败时，卡里直接能看那几次调用，不用滚到页底。"""
    page = _page("raw-fake-retry")
    assert "这一项看的是这些调用（4 条）" in page


def test_passing_cards_embed_nothing():
    """通过了就没有要看的东西——内嵌只会让页面变长。"""
    assert "这一项看的是这些调用" not in _page("raw-perfect")


def test_output_assertions_embed_nothing_even_when_they_fail():
    """`file_exists` 失败跟调用无关，硬塞一张调用表会把两件事混在一起。"""
    page = _page("raw-no-file")
    assert "这一项看的是这些调用" not in page


def test_evidence_sits_inside_the_already_open_group():
    """一次点击就够：失败的组默认展开，卡内证据是它的下一层。

    底部那份要两下（先滚到底、再点开），所以不能只靠它。
    """
    page = _page("raw-fake-retry")
    group_at = page.index('<details class="group" open>')
    embedded_at = page.index("这一项看的是这些调用")
    bottom_at = page.index("你实际发出去的过程")
    assert group_at < embedded_at < bottom_at, "卡内证据不在展开的失败组里"


def _view(*calls):
    return [{"call_index": i, "name": n, "params": {}, "status": "success"}
            for i, n in enumerate(calls, 1)]


def test_filtering_is_by_tool_name_not_by_matcher_logic():
    view = _view("fetch_orders", "read_file", "fetch_orders")
    assertion = {"type": "trace_sequence",
                 "evidence": {"expected": {"calls": [{"name": "fetch_orders"}]}}}
    picked = report_html._related_calls(assertion, view)
    assert [c["call_index"] for c in picked] == [1, 3], "按工具名筛错了"


def test_param_check_sees_every_call():
    """参数合规检查的是全部调用，筛掉任何一个都会让"0 处不合规"变成假话。"""
    view = _view("fetch_orders", "read_file")
    assertion = {"type": "trace_param_schema_valid", "evidence": {"expected": {"mode": "x"}}}
    assert len(report_html._related_calls(assertion, view)) == 2


def test_output_assertions_have_no_related_calls():
    view = _view("fetch_orders")
    for atype in ("file_exists", "json_field_equals", "trace_final_status"):
        assert report_html._related_calls({"type": atype, "evidence": {}}, view) == []


@pytest.mark.parametrize("name", FIXTURES)
def test_every_call_appears_exactly_as_many_times_as_intended(name):
    """收起不等于丢内容：页底一份全量，加卡内各一份。少一行是漏，多一行是重复渲染。"""
    report = run_fixture(name)
    page = report_html.render_html(report, task_id=name)
    view = report.get("trace_view") or []
    embedded = sum(
        len(report_html._related_calls(a, view))
        for a in report.get("assertions") or []
        if a.get("state") == "fail"
    )
    rows = len(re.findall(r"<tr><td>\d+</td>", page))
    assert rows == len(view) + embedded, (
        f"{name}：页面调用行 {rows} 行，应为页底 {len(view)} + 卡内 {embedded}"
    )
