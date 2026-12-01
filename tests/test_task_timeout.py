"""`task_timeout` 的真题消费者（B-59 方案 E，2026-12-01）。

## 这条码为什么值得单独一个文件

`task_timeout` 在词表里躺了整整两天没有真题消费者：`cases` 有、单元测试有、手写夹具也有，
唯独没有一道题能让参考 Agent **真的**超时。缺这一层，诊断报告就永远不会写出这一条，
复习层也就永远推不动它——一条死码等于一类错法永远诊断不出来。

三条更省事的路都被否掉了，理由记在 `docs/BACKLOG.md` B-59：

- **给假服务端加延迟**：那把"慢"绑在共享工具上，`correct` 形态跟着变慢，没有区分度；
- **调大调用次数**：那会同时打掉 R2（少拉/多拉），分不清"慢"和"数拉错了"；
- **手写一份 timeout 的 raw**：那是合成路径，证明不了"题目能引出这种错"——
  这正是 B-59 一直在区分的那件事。

## 判据分两层

1. **能引出**：同一道题上 `slow_repeat` 20/20 判 timeout、`correct` 20/20 判 completed。
   两端都要连跑 20 次，因为这条形态天生靠时间：单跑一次绿说明不了它稳，
   而"偶尔判成 completed"会让复习层收到一条假诊断。
2. **只打掉该打的那一条**：timeout 那份提交里 R1/R2/R3/R4 全 pass，只有 R5 fail 且只归因
   `task_timeout`。若形态顺手把产物也写坏了，分数同样是 0，但复习层会劝人"去重做一遍剔除逻辑"——
   那正是 B-59 反复强调的"同一个 0 分、不同错法"。
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import mock_tools as mt  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASK_PATH = ROOT / "tasks" / "dbg-008-tight-deadline.yaml"
GIT_HASH = "deadbee"
# 验收要求连跑 20 次。数字写在这里而不是塞进循环：它是一条**判据**（要证明稳），
# 不是"跑几次意思一下"。改小它等于放宽验收，应该连注释一起改。
RUNS = 20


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


def _report(task: dict, run: ra.AgentRun) -> dict:
    submission = {
        "submission_id": "sub-timeout-probe",
        "task_id": task["task_id"],
        "task_git_hash": GIT_HASH,
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": "2026-12-01T00:00:00Z",
        "invoke": {
            "duration_ms": run.duration_ms,
            "timeout_seconds": int(task["execution"]["invoke_timeout_seconds"]),
            "platform_retries": 0,
        },
    }
    built = tp.recompute_all(
        tp.assemble_raw(submission, task, trace=run.trace, artifacts=run.artifacts), task=task
    )
    return dr.build_report(task, built)


def test_the_variant_declares_the_tight_budget_and_inherits_the_rest(task):
    """2 秒是这道题唯一改掉的执行边界，其余（不代重试、超时写 timeout）必须继承母本。

    这条看起来琐碎，但它是 E 的前提：外评方案能成立，靠的就是"深合并只盖一个键"。
    哪天 `_merge_dict` 对嵌套 dict 的行为变了，这里先红，而不是等 20 次连跑里偶尔一次
    `final_status` 变 completed 才发现。
    """
    execution = task["execution"]
    assert execution["invoke_timeout_seconds"] == 2.0
    assert execution["platform_retry"] == 0, "平台代重试会顶掉 R3 想测的东西"
    assert execution["on_timeout"] == {"final_status": "timeout"}


def test_timeout_is_the_only_thing_that_breaks(task):
    """形态只让总耗时越界：产物、参数、重试全部正确，所以只有 R5 挂。"""
    run = _drive(task, "slow_repeat")
    report = _report(task, run)
    by_id = {a["id"]: a for a in report["assertions"]}
    assert by_id["R5_clean_exit"]["state"] == "fail"
    assert by_id["R5_clean_exit"]["error_patterns"] == ["task_timeout"]
    for rid in ("R1_file_exists", "R2_report_correct", "R3_retry_evidence",
                "R4_no_param_hallucination"):
        assert by_id[rid]["state"] == "pass", f"{rid} 不该被 timeout 形态打掉"
    # 门禁失败 ⇒ 本次 0 分，但 credit 层照常判定（B-07b 的 A 口径）——
    # 这条同时证明"超时"不会把计分项一起抹成 unscored。
    assert report["score"]["ratio"] == 0.0 and report["score"]["disqualified"] is True
    assert report["score"]["counterfactual_credit"] == report["score"]["total_weight"]


def test_the_slow_form_repeats_the_first_page_after_the_report_is_written(task):
    """磨蹭发生在收尾：产物先落地，之后才重复拉第 1 页。

    顺序是可核验的事实，不靠注释：读 `write_report` 的调用序号与最后两次拉取的序号比。
    """
    run = _drive(task, "slow_repeat")
    calls = run.trace["tool_calls"]
    write_at = [c["call_index"] for c in calls if c["name"] == "write_report"]
    assert len(write_at) == 1
    tail = [c for c in calls if c["call_index"] > write_at[0]]
    assert len(tail) == ra.SLOW_REPEAT_FETCHES, f"收尾应恰好重拉 {ra.SLOW_REPEAT_FETCHES} 次"
    assert {c["params"].get("offset") for c in tail} == {0}, "重复拉的是第 1 页"
    assert {c["status"] for c in tail} == {"success"}, "重复拉本身不是错误，它只是多余"
    assert run.artifacts, "超时不等于没交：产物在越界之前就写好了"


@pytest.mark.parametrize("flaw,expected", [("correct", "completed"),
                                           ("slow_repeat", "timeout")])
def test_twenty_runs_each_way_are_stable(task, flaw, expected):
    """验收：两端各连跑 20 次，20/20 落到自己那一侧。

    单跑一次绿说明不了稳定性——这条形态靠时间，而时间在机器上有抖动。
    余量：正确侧实测 8–51ms（时限 2.0s，40 倍），磨蹭侧 3017–3107ms（1.5 倍）。
    """
    statuses = [_drive(task, flaw).trace["final_status"] for _ in range(RUNS)]
    hit = sum(1 for s in statuses if s == expected)
    assert hit == RUNS, (
        f"{flaw} 只有 {hit}/{RUNS} 次判成 {expected}；"
        f"其余是 {sorted({s for s in statuses if s != expected})}——"
        "时间余量不够，先调 SLOW_REPEAT_SLEEP_S 或这道题的时限，别放宽这条断言"
    )


def test_other_skeletons_refuse_the_form(task, tmp_path):
    """一套骨架不能假装实现另一套的形态：定位题拿到 `slow_repeat` 必须在构造期就拒。

    构造期拒，测试才会红在正确的地方；放到 `run()` 里会被那条 `except` 收走，
    变成一份 `crashed` 的 trace，看起来像"任务坏了"。
    """
    locate = dr.load_task(ROOT / "tasks" / "fix-001-token-expiry.yaml")
    with pytest.raises(ra.AgentError, match="不属于骨架"):
        ra.ReferenceAgent(locate, ra.ToolClient("http://127.0.0.1:1"), flaw="slow_repeat")
