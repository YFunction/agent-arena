"""故障没被注入时，不替学习者认「没重试」（B-64，2026-12-01）。

## 这条规则在修什么

参数畸形那**两档**（`param_missing` / `param_range`）里，**故障注入从来没发生**：

- 缺必填、越界 ⇒ 服务端 400，请求在门口就被拒（`param_missing` / `param_range` 还会连带崩）。

**`param_type` 不在此列（B-68，2026-12-03）**：它原本也在这条规则里，理由是"类型错时覆盖判定
算不出来"。但那是**两层口径打架**造成的假象——服务端 `int()` 强转照给数据，覆盖层却用严格
isinstance 判"不算命中"，于是故障静默消失。B-68 把两层收到同一个 `page_int` 之后，
`{"offset": "10"}` 会正常打到故障点，R3 有东西可判（实测判 pass）。所以这条规则只保护
**真的没走到注入点**的那两档；`param_type` 的错由 R4 照常指出，不再需要 R3 免责。

两种情况的共同点是：那个 500 从没出现过。旧实现落到
`fault_point_not_reached → no_retry`，把「考场没给出失败可重试」写成「他遇到失败就放弃」。
两条码给学习者的下一步动作相反——一个去学重试策略，一个去改参数，而后者 R4 报得很清楚。

所以 `trace_sequence` 判不出 pass 且故障点一次没被触达时，只要有「请求被 4xx 拒」或
「匹配字段缺失/类型不对」的证据，就判 `unscored / fault_not_triggered`：
不产出错误模式、不计掌握度。

## 五条判据（缺一条这条规则就会被写歪）

1. **该改的改了**：两档「走不到注入点」的参数违规都变成 unscored，且**没有**错误模式
   （第三档 `param_type` 已被 B-68 修好、不再走这条，见文首）；
2. **边界一：故障真发生过就不放过**——`no_retry` 形态（打到故障页、然后放弃）照判 fail。
   这是全库出现最多的一条码，洗白它会毁掉诊断；
3. **边界二：一次都没调不放过**——`no_tool_calls` 是真失败，不许被"没证据"掩护；
4. **边界三：崩溃本身不构成免责**——4xx 与故障未触达两个条件缺一不可，
   否则「跑崩了」就成了全科免死金牌；
5. **改的是归因，不是分数**：同一份提交里 R3 从 fail 改 unscored，ratio 一个字不变
   （`CREDIT_CONTRIBUTION` 里两者贡献都是 0，分母按权重之和固定）。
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
from arena import trace_pipeline as tp  # noqa: E402

TASK_PATH = ROOT / "tasks" / "dbg-001-order-report.yaml"
R3 = "R3_retry_evidence"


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


def _r3(task: dict, trace: dict) -> dict:
    return ae.evaluate(ae.load_r3_spec(TASK_PATH), trace, None,
                       task["trace_requirements"]["minimum"])


def _report(task: dict, trace: dict, artifacts: dict, *, r3_as_fail: bool = False) -> dict:
    submission = {
        "submission_id": "sub-fault",
        "task_id": task["task_id"],
        "task_git_hash": "deadbee",
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": "2026-12-01T00:00:00Z",
        "invoke": {"duration_ms": 100, "timeout_seconds": 60, "platform_retries": 0},
    }
    built = tp.recompute_all(
        tp.assemble_raw(submission, task, trace=trace, artifacts=artifacts), task=task
    )
    if r3_as_fail:
        # 把「B-64 之前」的判定放回去，用来比分数与归因
        for item in built["assertion_results"]:
            if item["id"] == R3:
                item.pop("reason_code", None)
                item.update({"state": "fail", "error_patterns": ["no_retry"]})
    return dr.build_report(task, built)


# ── 该改的改了 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "flaw,pattern,blocked_by",
    [
        ("param_missing", "param_missing_required", "被 400 拒绝"),
        ("param_range", "param_out_of_range", "被 400 拒绝"),
    ],
)
def test_a_param_violation_that_kills_the_fault_is_not_a_retry_failure(
    task, flaw, pattern, blocked_by
):
    """两档「走不到注入点」的参数违规：R3 不再说「没重试」，R4 照旧指出错在哪条参数上。"""
    run = _drive(task, flaw)
    result = _r3(task, run.trace)
    assert result["state"] == "unscored", f"{flaw}: 故障没被注入，不该判 fail"
    assert result["reason_code"] == "fault_not_triggered"
    assert not result.get("error_patterns"), "unscored 不许产出错误模式（那正是冤枉人的来源）"
    blocked = result["evidence"]["observed"]["fault_blocked_by"]
    assert any(blocked_by in item for item in blocked), blocked

    report = _report(task, run.trace, run.artifacts)
    r4 = next(a for a in report["assertions"] if a["id"].startswith("R4_no_param"))
    assert r4["state"] == "fail" and r4["error_patterns"] == [pattern], (
        "参数错必须仍由 R4 说出来——这条规则免的只有 R3 那句话，不是把问题藏起来"
    )
    gaps = {g["skill_id"] for g in report["skill_gaps"]}
    assert "failure_retry" not in gaps, "故障从没发生，不许给失败重试记一笔"
    assert "tool_param_validation" in gaps


# ── 边界一：故障真发生过，照判 fail ──────────────────────────────────────


def test_a_fault_that_really_happened_is_still_no_retry(task):
    """`no_retry` 形态：打到故障页、遇到 500、然后就走了。

    这是 `no_retry` 的**正当用法**（也是全库最多的一条码）。规则只对「故障根本没出现」
    生效，一旦 `projected` 非空就必须照判——否则等于把所有放弃重试的人都放过。
    """
    run = _drive(task, "no_retry")
    result = _r3(task, run.trace)
    assert result["state"] == "fail"
    assert result["error_patterns"] == ["no_retry"]
    assert "reason_code" not in result
    assert "fault_blocked_by" not in result["evidence"]["observed"]


# ── 边界二：一次都没调，照判 fail ────────────────────────────────────────


def test_never_calling_the_tool_is_still_no_retry(task):
    """只写了产物、根本没调 fetch_orders：`no_tool_calls` 是真失败。

    不许被「没有证据」掩护——连试都没试，比"试了没重试"更该说。
    """
    run = _drive(task, "correct")
    only_write = [c for c in run.trace["tool_calls"] if c["name"] == "write_report"]
    trace = copy.deepcopy(run.trace)
    trace["tool_calls"] = [{**only_write[0], "call_index": 1}]
    result = _r3(task, trace)
    assert result["state"] == "fail"
    assert result["error_patterns"] == ["no_retry"]


def test_one_bad_call_among_usable_ones_is_still_no_retry(task):
    """三次调用里只有一次参数坏了，另外两次可用 ⇒ 故障本来有机会被触发 ⇒ 照判 fail。

    这条钉的是「**每一次**都不可用」这个量词。写成"只有一次不可用"等于给所有
    传错一次参数的人开后门：他后面还有两次好好的调用，故障却没被触发，
    那就是没翻到故障页，是真的没重试。
    """
    run = _drive(task, "correct")
    calls = [c for c in run.trace["tool_calls"]
             if c["name"] == "fetch_orders" and c["status"] == "success"]
    assert len(calls) >= 2, "夹具至少要两次成功调用，才分得清「一次坏」与「次次坏」"
    for item in calls:
        item["params"]["offset"] = 0  # 参数合法，但永远不覆盖第 10 条
    calls[0]["params"]["offset"] = None  # 只有这一次坏
    trace = copy.deepcopy(run.trace)
    trace["tool_calls"] = [{**item, "call_index": i} for i, item in enumerate(calls, 1)]
    trace["final_status"] = "completed"

    result = _r3(task, trace)
    assert result["state"] == "fail", "一次坏、两次好，不许免责"
    assert result["error_patterns"] == ["no_retry"]
    assert "fault_blocked_by" not in result["evidence"]["observed"]


# ── 边界三：崩溃本身不构成免责 ────────────────────────────────────────────


def test_a_crash_without_a_rejected_request_is_still_no_retry(task):
    """崩了、故障页没翻到、也没有任何 4xx —— 这就是真的没重试。

    两个条件（4xx 或参数畸形 + 故障未触达）缺一不可。只按「崩溃就放过」写，
    等于给所有跑崩的人一张免死金牌。
    """
    run = _drive(task, "correct")
    trace = copy.deepcopy(run.trace)
    trace["tool_calls"] = [trace["tool_calls"][0]]  # 只拉了第 1 页，全 200
    trace["final_status"] = "crashed"
    result = _r3(task, trace)
    assert result["state"] == "fail"
    assert result["error_patterns"] == ["no_retry"]


# ── 第四条：改归因不改分数 ────────────────────────────────────────────────


def test_unscored_and_fail_contribute_the_same_credit():
    """「改归因不改分数」的结构判据：unscored 与 fail 的 credit 贡献都是 0。

    **为什么从集成测试降级成结构测试**：这条原本是拿 `param_type` 当样本跑端到端的
    （R3 判 fail vs 判 unscored，ratio 都是 0.5）。B-68 把 `param_type` 修好之后，
    "有分又 unscored"的形态在本题族里不存在了——另外两档 `param_missing` / `param_range`
    会连带把整份提交判 disqualified（ratio 恒 0、分母不进），拿它们比对是 0.0 == 0.0 的空转。
    与其留一条假绿的集成断言，不如把真正支撑它的那一行**直接**钉住；
    端到端那半由 `test_a_param_violation_that_kills_the_fault_is_not_a_retry_failure`
    的 `failure_retry 不进 gaps` 覆盖。
    """
    from arena import diagnosis_report as report_mod

    contribution = report_mod.CREDIT_CONTRIBUTION
    assert contribution["unscored"] == contribution["fail"] == 0, (
        "两者贡献一旦不同，「改归因」就会顺手改分数——那正是这条规则当初要防的"
    )
    assert contribution["pass"] == "weight", "分母按权重之和固定，pass 拿满权重"




def test_param_type_now_reaches_the_fault_instead_of_being_excused(task):
    """`param_type`（`{"offset": "10"}`）必须打到故障点：R3 有东西可判，不是 unscored。

    B-68 的反向锁：谁把 `page_covers` 改回严格 isinstance，故障就又静默消失，
    学生会在一场"考点根本没出现"的考试里被判做对。
    """
    run = _drive(task, "param_type")
    hits = [c for c in run.trace["tool_calls"]
            if c.get("name") == "fetch_orders" and c.get("http_status") == 500]
    assert hits, "字符串分页参数没有走到故障点（故障又静默消失了）"
    result = _r3(task, run.trace)
    assert result["state"] != "unscored", "故障打出来了，R3 不许再以「没触达」为由免责"


# ── 第五档：目标不存在（B-67）──────────────────────────────────────────────
# B-64 把 4xx 里两种被拒塞进同一个口袋：「参数不合法」该豁免（R4 会报），
# 「目标不存在」不该——后者没人认领，就变成一场没人负责的失败。
# 判据是 trace 里记的 error 码，不是状态码，也不去问 R4 怎么判（两条断言各自独立跑）。

FIX_PATH = ROOT / "tasks" / "fix-001-token-expiry.yaml"


def test_wrong_target_has_an_owner_now():
    """读错文件（404 `file_not_found`）：R3 判 fail 并归到 `wrong_target`，R4 仍是 pass。"""
    task = dr.load_task(FIX_PATH)
    run = _drive(task, "wrong_path")
    report = _report(task, run.trace, run.artifacts)
    r3 = next(a for a in report["assertions"] if a["id"] == R3)
    assert r3["state"] == "fail", "目标错不许再以「故障没触达」为由免责"
    assert r3["error_patterns"] == ["wrong_target"]

    r4 = next(a for a in report["assertions"] if a["id"].startswith("R4_"))
    assert r4["state"] == "pass", (
        "path 是合法字符串 ⇒ R4 绿。所以这条失败只剩 R3 能认领，这正是原来的洞"
    )


def test_the_split_is_by_error_code_not_by_status_code():
    """同一份轨迹，只把 error 码从「目标不存在」换成「参数不合法」⇒ 回到豁免。

    这条钉的是判据本身：如果哪天有人按 `400 <= status < 500` 一刀切，两边会同时变，
    这条必红。它是"按谁记账切"的可执行版本。
    """
    task = dr.load_task(FIX_PATH)
    run = _drive(task, "wrong_path")
    trace = copy.deepcopy(run.trace)
    for item in trace["tool_calls"]:
        if item.get("error") in ae.TARGET_MISSING_ERRORS:
            item["error"] = "bad_request"          # 目标类 → 参数类，状态码仍是 404
    report = _report(task, trace, run.artifacts)
    r3 = next(a for a in report["assertions"] if a["id"] == R3)
    assert r3["state"] == "unscored", (
        "参数类被拒要维持 B-64 的豁免；不豁免会把「服务端拒了参数」写成「他找错目标」"
    )
    assert r3["reason_code"] == "fault_not_triggered"
