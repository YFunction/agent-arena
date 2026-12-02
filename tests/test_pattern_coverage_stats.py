"""覆盖闸门的**分母**（B-69）。

`seen` 只说「哪些码被引出来了」，不说这个结论建立在多大的样本上。跳过判据一旦生效
（`slow_repeat` 在时限充裕的题上跳过），「19/19 有消费者」仍然绿，但绿的是缩小后的样本。
这里钉住三件事：跳过要留可读原因、跑不起来不许冒充「没触发」、gate 把失败也当红。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import pattern_coverage as pc  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import reference_agent as ra  # noqa: E402

TASK = ROOT / "tasks" / "dbg-001-order-report.yaml"
# 只留一个形态，让每条用例跑 2 次（两个预算）而不是十几次——单题也要几秒，
# 而这里要验的是统计与呈现，不是形态本身。
ONE_FLAW = ("correct",)


@pytest.fixture(scope="module")
def task() -> dict:
    return dr.load_task(TASK)


def _only(monkeypatch, flaws: tuple[str, ...]) -> None:
    template = dr.load_task(TASK)["variant_template_id"]
    monkeypatch.setattr(ra, "_TEMPLATE_FLAWS", {template: flaws})


def test_skip_comes_with_a_computable_reason(monkeypatch):
    """跳过要能回答「为什么跳过」——「我觉得没意义」不算理由，这条规则是算出来的。"""
    _only(monkeypatch, ("slow_repeat",))
    monkeypatch.setattr(pc, "_slow_form_cannot_time_out", lambda task: True)

    seen, stats = pc.scan([TASK])

    assert seen == {}, "全跳过了就不该有任何消费者"
    assert stats.ran == 0 and stats.planned == 0
    assert len(stats.skipped) == 2, "两个预算各算一个运行单元，跳过也要按单元记账"
    assert {tag.split("/")[1] for tag, _ in stats.skipped} == {"slow_repeat"}
    for _, reason in stats.skipped:
        assert "不可能超时" in reason, f"原因要能自证，实际是：{reason}"
        assert "时限 60s" in reason, "把判定用的数字写出来，读的人才能复核"


def test_a_failed_run_is_named_not_swallowed(monkeypatch):
    """跑不起来的单元要留名继续跑——以前一抛就把整轮扫描带走，谁也看不出是哪一格。"""
    _only(monkeypatch, ONE_FLAW)

    def boom(*_a, **_kw):
        raise RuntimeError("形态不存在")

    monkeypatch.setattr(pc, "_run", boom)

    seen, stats = pc.scan([TASK])

    assert seen == {}
    assert stats.ran == 0
    assert len(stats.failed) == 2, "两个预算各失败一次，都要记"
    for tag, why in stats.failed:
        assert tag.startswith("dbg-001-order-report/correct"), tag
        assert "RuntimeError: 形态不存在" in why


def test_counts_are_consistent_and_printed(monkeypatch, capsys):
    """正常一轮：恒等式成立，且分母真的印出来（不印就等于没有）。"""
    _only(monkeypatch, ONE_FLAW)

    seen, stats = pc.scan([TASK])

    assert stats.planned == stats.ran + len(stats.failed) == 2
    assert stats.ran == 2 and not stats.skipped and not stats.failed
    # `correct` 形态本就一个错误模式都不该产出：全过还检出错误，才是真问题
    assert seen == {}

    pc._print_sample(stats)
    out = capsys.readouterr().out
    assert "2 个运行单元" in out
    assert "跑了 2 / 跳过 0 / 失败 0" in out


def test_gate_turns_red_on_failures_not_only_on_gaps():
    """gate 的两个红因：白名单外空转、**以及**有运行失败（失败那格没有产出证据）。"""
    assert pc._exit_code(unexpected=[], failed=[], gate=True) == 0
    assert pc._exit_code(unexpected=["no_retry"], failed=[], gate=True) == 1
    assert pc._exit_code(unexpected=[], failed=[("t/f", "X: y")], gate=True) == 1
    # 不带 --gate 时只报告、不判红
    assert pc._exit_code(unexpected=["no_retry"], failed=[("t/f", "X: y")], gate=False) == 0
