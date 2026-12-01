"""截断轨迹不替学习者认错（B-63，2026-12-01）。

## 这条规则在修什么

B-59 方案 E 让超时第一次真的跑了起来，于是暴露出**生产语义**和参考执行器不一样：

- 参考执行器的 `slow_repeat`：活全干完了才磨蹭 ⇒ 轨迹完整 ⇒ R1–R4 照常判定；
- 真实超时：**跑一半被掐断** ⇒ 后面那几步根本没跑 ⇒ 可 R3 会判 fail 并归因 `no_retry`。

后者把「没跑到」写成了「没做对」。对学习者的后果是具体的：他明明是被时限截断，
报告却说「失败了没有再试」——复习层据此推一道重试题，而他真正该做的是把流程缩短。

所以 R3/R6（`trace_sequence`）在 `final_status=timeout` 且判不出 pass 时改判
`unscored / trace_truncated`：不产出错误模式、不计掌握度（决策 7 的同一个形状）。

## 四条判据（缺一条这条规则就会被写歪）

1. **该改的改了**：截断 + timeout ⇒ unscored，且**没有**错误模式；
2. **不该改的没动**：同一条轨迹、终态写成 `completed` ⇒ 仍旧 fail + `no_retry`。
   这一条防的是"只要调用少就放过"——那会把真正的`没重试`全洗白；
3. **超时但不截断的不受影响**：`slow_repeat` 那份完整轨迹上 R3 照样 pass。
   这一条防的是"一看 timeout 就放过"，那等于让超时变成全科免死金牌；
4. **改的是归因，不是分数**：同一份提交里 R3 从 fail 改 unscored，ratio 一个字不变
   （门禁已经把分记 0 了），变的是 `skill_gaps`——不再给 `failure_retry` 记一笔。
"""

from __future__ import annotations

import copy
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import assertion_evaluator as ae  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import mock_tools as mt  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import report_html  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASK_PATH = ROOT / "tasks" / "dbg-001-order-report.yaml"
PROBE_PATH = ROOT / "tasks" / "dbg-008-tight-deadline.yaml"


@pytest.fixture(scope="module")
def task() -> dict:
    return dr.load_task(TASK_PATH)


def _drive(task: dict, flaw: str) -> ra.AgentRun:
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        return ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"), flaw=flaw).run()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


@pytest.fixture(scope="module")
def truncated_trace(task) -> dict:
    """一条**真的**被截断的轨迹：跑到故障点就没了。

    不手写 tool_calls：让参考 Agent 用 `correct` 真跑一遍（前两次调用就是
    「拉第 1 页成功 → 故障页 503，随后重试成功」），再把**故障点之后**的调用全切掉、
    终态改成 timeout。这正是超时被掐断时轨迹的样子：故障刚打完，恢复动作还没发出去。
    手写的轨迹证明不了"这个形状真实超时会产出来"。
    """
    run = _drive(task, "correct")
    calls = run.trace["tool_calls"]
    assert len(calls) > 2, "这次运行本该还有重试与写产物的调用"
    return {**run.trace, "final_status": "timeout", "tool_calls": calls[:2]}


def _r3(task: dict, trace: dict) -> dict:
    spec = ae.load_r3_spec(TASK_PATH)
    return ae.evaluate(spec, trace, None, task["trace_requirements"]["minimum"])


def test_a_truncated_run_is_not_blamed_for_not_retrying(task, truncated_trace):
    result = _r3(task, truncated_trace)
    assert result["state"] == "unscored"
    assert result["reason_code"] == "trace_truncated"
    assert not result.get("error_patterns"), "unscored 不许产出错误模式（那正是冤枉人的来源）"
    # 证据里要留下"这是被截断的"，否则事后查不出为什么这条没判
    assert result["evidence"]["extra"]["truncated"] is True


def test_the_same_trace_judged_completed_still_fails(task, truncated_trace):
    """同样两条调用，终态写成 completed ⇒ 这就是**真的**没重试，必须照判 fail。

    防"只要调用少就放过"：那会把所有 `no_retry` 洗白，而 `no_retry` 是全库出现
    最多的一条码（158 次）。
    """
    done = {**truncated_trace, "final_status": "completed"}
    result = _r3(task, done)
    assert result["state"] == "fail"
    assert result["error_patterns"] == ["no_retry"]
    assert "reason_code" not in result


def test_a_timeout_that_still_walked_the_steps_passes(task):
    """超时 ≠ 免死金牌：`slow_repeat` 的轨迹是完整的，R3 必须照常判 pass。"""
    probe = dr.load_task(PROBE_PATH)
    run = _drive(probe, "slow_repeat")
    assert run.trace["final_status"] == "timeout"
    # spec 从**合并后**的任务里取：`ae.load_r3_spec()` 读的是裸 YAML，
    # 而这道题是变体（rubric 全在母本），裸读会 KeyError。
    spec = copy.deepcopy(next(r for r in probe["rubric_credit"]
                              if r["id"] == "R3_retry_evidence"))
    result = ae.evaluate(spec, run.trace, None, probe["trace_requirements"]["minimum"])
    assert result["state"] == "pass"


def test_a_crash_is_deliberately_not_covered(task, truncated_trace):
    """`crashed` 不进**这条**规则——这是一条刻意的边界，不是漏做。

    这份轨迹已经打到过故障页（两次调用里第二次就是 500）。垮掉之后没再试，是**真的**
    没重试，所以照判 fail。规则免的是「故障根本没出现」，不是「跑崩了」。

    B-64 之后多了一条相邻规则：崩溃且**故障从未被注入**（请求被 4xx 拒、或覆盖判定算不出来）
    时归因也会改，但那条的理由不是崩溃本身，见 `tests/test_fault_not_triggered.py`
    与 `docs/executor-semantics.md` §1.3。要改本条的判断，请连模块文档 §S3-3-6 一起改。
    """
    crashed = {**truncated_trace, "final_status": "crashed"}
    result = _r3(task, crashed)
    assert result["state"] == "fail"
    assert result["error_patterns"] == ["no_retry"]


# ── 改的是归因，不是分数 ───────────────────────────────────────────────────


def _report_from(task: dict, trace: dict) -> dict:
    """截断轨迹 → 五条断言现算 → 报告（不手写 assertion_results）。"""
    submission = {
        "submission_id": "sub-truncated",
        "task_id": task["task_id"],
        "task_git_hash": "deadbee",
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": "2026-12-01T00:00:00Z",
        "invoke": {"duration_ms": 1900, "timeout_seconds": 60, "platform_retries": 0},
    }
    built = tp.recompute_all(tp.assemble_raw(submission, task, trace=trace, artifacts={}),
                             task=task)
    return dr.build_report(task, built)


@pytest.mark.parametrize("status,expect_gap", [("timeout", False), ("completed", True)])
def test_only_the_attribution_changes_not_the_score(task, truncated_trace, status, expect_gap):
    """同一份截断轨迹：终态 timeout ⇒ 不给 `failure_retry` 记失败；写成 completed ⇒ 照记。

    分数两边都是 0（没有产物，门禁拦下），**变的只有归因**——以前那次会给
    `failure_retry` 记一笔失败证据，而这笔证据进掌握度就是"这个技能不会"。
    """
    report = _report_from(task, {**truncated_trace, "final_status": status})
    assert report["score"]["ratio"] == 0.0
    r3 = next(a for a in report["assertions"] if a["id"] == "R3_retry_evidence")
    gaps = {g["skill_id"] for g in report["skill_gaps"]}
    if expect_gap:
        assert r3["state"] == "fail"
        assert "failure_retry" in gaps
    else:
        assert r3["state"] == "unscored" and r3["reason_code"] == "trace_truncated"
        assert "failure_retry" not in gaps, "截断的运行不该给失败重试记一笔"


def test_the_page_does_not_call_an_unscored_line_a_missing_explanation(task, truncated_trace):
    """这一格不许写「没有更细的说明」，也不许只留一句安抚话。

    以前 `unscored` 与 `fail` 共用那句兜底文案；B-63 之后超时截断会落到这一格，
    学习者点进去看到「把过程发回给我，我来补」只会更糊涂。
    B-66 起这一格改成「事实句 + 下一步」（`docs/unscored-reasons-v0.yaml`）：
    截断就说「缩短流程」，不再是一句「没算分」。也不许把 `final_status` /
    `trace_truncated` 这类引擎词漏回页面（那一页的硬口径）。
    """
    report = _report_from(task, truncated_trace)
    body = report_html.render_html(report).split("</style>", 1)[-1]
    assert "没有更细的说明" not in body
    assert "流程没跑完" in body, "原因要写出来：这条断言不是没判，是跑不完"
    assert "把流程缩短" in body, "缺这一句，这一格还是只有结论、没有下一步"
    assert "final_status" not in body and "trace_truncated" not in body


# ── B-65：截断豁免的外延不能大于它的理由（外评 2026-12-01 核出）─────────────


def test_a_fault_answered_before_the_cut_is_still_judged(task):
    """打到故障页 → **换页走了** → 又干了两步才超时：判定必须与 `completed` 一致。

    这是外评核出的翻转：同一条轨迹只改终态，`completed` 判 `retry_wrong_params`、
    `timeout` 判「没有证据」。后者把「他没回到故障页」这件**已经被观测到**的事实
    换成了「没跑完」，于是专属诊断和动作句（"重试要落在失败的那一页"）整体消失。

    轨迹用 `retry_from_start` 真跑一遍再改终态：手写证明不了"这个形状真的会发生"。
    """
    run = _drive(task, "retry_from_start")
    calls = run.trace["tool_calls"]
    assert len(calls) >= 3, "这次运行本该包含换页重试与收尾"
    trace = {**run.trace, "final_status": "timeout"}

    result = _r3(task, trace)
    assert result["state"] == "fail", "故障之后还有调用，那件事已经答完了，不许豁免"
    assert result["error_patterns"] == ["retry_wrong_params"]
    assert result.get("reason_code") is None


def test_retrying_to_exhaustion_before_the_cut_is_still_judged(task):
    """同页重试到耗尽、然后写报告、再超时 ⇒ `retry_exhausted`。

    这条只能手写：mock 的故障只注入一次（命中后放行），真跑产不出「连续三次全败」。
    手写的是**外部服务持续故障**时的形状，用途是钉住「耗尽」这半条分支——
    它同样满足"故障之后还有调用"，因此也不再被截断豁免。
    """
    def c(idx, name, params, status, http):
        return {"call_index": idx, "name": name, "params": params,
                "status": status, "http_status": http, "result_summary": {}}

    trace = {
        "final_status": "timeout",
        "tool_calls": [
            c(1, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500),
            c(2, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500),
            c(3, "fetch_orders", {"offset": 10, "limit": 10}, "error", 500),
            c(4, "write_report", {"path": "/workspace/report.json", "content": "{}"},
              "success", 200),
        ],
    }
    result = _r3(task, trace)
    assert result["state"] == "fail"
    assert result["error_patterns"] == ["retry_exhausted"]


def test_a_fault_at_the_very_end_is_still_excused(task, truncated_trace):
    """故障点就是最后一条调用 ⇒ 仍然豁免。这条是 B-63 原本要护的形状，不能被 B-65 带走。"""
    assert truncated_trace["tool_calls"][-1]["status"] == "error", "夹具最后一条就该是故障"
    result = _r3(task, truncated_trace)
    assert result["state"] == "unscored" and result["reason_code"] == "trace_truncated"
