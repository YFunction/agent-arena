"""共享样式层与四态视觉身份的判据（B-79 / B-80）。

这两条都是「结构判据」而不是「看起来对不对」：
- 人眼看不出"颜色定义散在三处"，但测试能；
- 人眼也分得清四态，但"两个态共用一个 class"只有测试能拦住。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from arena import report_html, submission_api, ui
from arena.trace_pipeline import run_fixture

ROOT = Path(__file__).resolve().parents[1]
RENDERERS = {
    "report_html.py": ROOT / "src" / "arena" / "report_html.py",
    "hosting.py": ROOT / "src" / "arena" / "hosting.py",
    "submission_api.py": ROOT / "src" / "arena" / "submission_api.py",
}


def _style_of(page: str) -> str:
    return page.split("<style>", 1)[1].split("</style>", 1)[0]


# ── B-80：颜色只能有一个来源 ──────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(RENDERERS))
def test_renderers_hold_no_raw_colour(name):
    """三个渲染器的源码里不许出现十六进制色值——它们在 `ui.TOKENS` 里，只此一处。

    **为什么钉源码而不是渲染结果**：渲染结果里一定有颜色（CSS 变量已展开），
    那看不出"定义"在哪。钉源码才拦得住"顺手在页面里写个 #ccc"。
    """
    source = RENDERERS[name].read_text(encoding="utf-8")
    hits = re.findall(r"#[0-9a-fA-F]{6}\b", source)
    assert not hits, (
        f"{name} 里出现了裸色值 {sorted(set(hits))}；"
        "颜色必须放进 ui.TOKENS，否则换皮肤时这里不会跟着变"
    )


def test_tokens_are_the_only_place_colours_live():
    """令牌段里确实有颜色，且基础/报告段只引用变量——两半都要成立。"""
    assert re.search(r"--brand:\s*#[0-9a-fA-F]{6}", ui.TOKENS), "令牌段没有主色"
    for part, text in (("BASE", ui.BASE), ("REPORT", ui.REPORT)):
        assert not re.findall(r"#[0-9a-fA-F]{6}\b", text), (
            f"ui.{part} 里还有裸色值——它只能引用 var(--*)"
        )


def test_both_rendered_pages_carry_the_shared_layer():
    """真渲染两页，`<style>` 里必须能看到令牌——证明走的是同一份，不是各抄一遍。"""
    report_page = report_html.render_html(run_fixture("raw-perfect"))
    session_page = submission_api._empty_session_page("tok", "还没有记录")

    for label, page in (("报告页", report_page), ("空会话页", session_page)):
        css = _style_of(page)
        assert "--brand:" in css, f"{label}没有接入共享令牌"
        assert ".tag.blocked" in css, f"{label}缺少四态里的 blocked 样式"


def test_layout_width_is_a_token_not_a_magic_number():
    """版心也是令牌：空会话页只覆盖 `--measure` 的**值**，不再另写一条 max-width。"""
    css = _style_of(submission_api._empty_session_page("tok", "x")).replace(" ", "")
    assert "main{--measure:560px;}" in css, "空会话页没有用令牌覆盖版心"
    assert "max-width:560px" not in css, "还在手写宽度数字；它该改 --measure"
    assert "max-width:var(--measure)" in css


# ── B-79：四态四档，两个"没判"必须彼此可分 ────────────────────────────────

def test_four_states_map_to_four_distinct_classes():
    """四个状态不许有两个指向同一个 class——共用一档就是"冤枉人"的入口。"""
    mapping = report_html.STATE_CLASS
    assert set(mapping) == {"pass", "fail", "blocked", "unscored"}
    assert len(set(mapping.values())) == 4, f"有状态共用了视觉身份：{mapping}"


def test_every_state_class_has_a_rule_and_a_glyph():
    """每个 class 都要有样式，且带一个**非颜色**的前缀符号。

    灰度打印和色盲用户只能靠符号 + 文案；只给底色等于没给。
    """
    css = ui.STYLE
    for state, cls in report_html.STATE_CLASS.items():
        assert f".tag.{cls}:" in css or f".tag.{cls} " in css, f"{cls} 没有样式规则"
        block = re.search(rf"\.tag\.{cls}::before\s*\{{[^}}]*\}}", css)
        assert block, f"{cls} 缺少 ::before 符号（灰度下就只剩颜色可分了）"
        assert "content:" in block.group(0)


def test_blocked_and_unscored_are_not_the_same_colour():
    """两种"没判"的色值必须不同：一个是"他没跑完"，一个是"我们没证据"。"""
    assert ui.TOKENS.count("--blocked-bg") == 1
    assert ui.TOKENS.count("--unscored-bg") == 1
    colours = dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", ui.TOKENS))
    assert colours["--blocked-bg"] != colours["--unscored-bg"]
    assert colours["--blocked-ink"] != colours["--unscored-ink"]


def test_state_labels_stay_four_and_do_not_borrow_fail_wording():
    """文案层不许把两种"没判"说成"没过"——这是 B-79 的语义底线。"""
    labels = report_html.STATE_LABEL
    assert set(labels) == {"pass", "fail", "blocked", "unscored"}
    fail_words = {"没过", "失败", "错误", "不对"}
    for state in ("blocked", "unscored"):
        assert labels[state] not in fail_words, f"{state} 的文案被写成了失败"
