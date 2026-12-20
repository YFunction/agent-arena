"""第四套 rubric 骨架（tpl-agent-basics 地基题）的约束测试。

前三套分别考「信息齐了能不能干对」「证据齐了能不能推对」「信息不齐时怎么办」。
这一套考**信息在工具里时先不先取**：汇总规则只出现在一次工具调用的返回里，
不先取到就一定会算错。

所以本文件只锁这件新事，不重复验另三套已有的部分：

**A. 判分真的分得开三种人**
   correct         取 → 拉 → 算        ⇒ 满分
   fetch_after_act 先拉完才回头取      ⇒ **只** R7 失败（R2 仍满分）
   search_skipped  一次都不取          ⇒ R7 失败，且写不出出处，R2 也失败
   `fetch_after_act` 那条是关键：如果它连带把 R2 也打掉，"R7 是独立维度"就只是句空话。

**B. 错误模式分得清"没取"与"取晚了"**
   两种给学习者的建议不同（一个教"先别猜"，一个教"取数要放在动手前"）。

**C. 缺席的另一半：题面不许写规则**
   交接族反向锁的是页大小；本骨架反向锁的是**被剔的 status 字面量**——
   写出来 R7 就退化成"照着题面抄"。同时正向锁：题面必须点名工具与 topic，
   否则学习者不知道从哪取，那变成猜谜。

**D. 出处可判**
   产物里的 `source_doc` 必须与取回来的那份资料的 id 一致：写错一份会被指出来，
   而 R7 仍然 pass（抓住它的是结果断言，不是"有没有取"那条）。
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import authoring  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import mock_tools as mt  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

GIT_HASH = "deadbee"
REPORT = "/workspace/report.json"


def _mem_tasks() -> list[Path]:
    """按 `family_id` 从任务库动态取，不写死题号。

    写死的代价不是红，是**静默漏验**：以后往这个家族加变体时，它自动落在骨架约束之外，
    测试却全绿——locate 族在扩到 5 题时踩过这个坑（见 test_locate_skeleton.py）。
    """
    files: list[Path] = []
    for path in sorted((ROOT / "tasks").glob("*.yaml")):
        if "family_id: mem-basics" in path.read_text(encoding="utf-8"):
            files.append(path)
    return files


MEM_TASKS = _mem_tasks()

# 形态 → 期望状态（只列**该形态有差异**的断言；没列的必须与 correct 相同）。
FLAW_STATES = {
    "correct": {},
    "fetch_after_act": {"R7_evidence_grounding": "fail"},
    "search_skipped": {"R7_evidence_grounding": "fail", "R2_report_correct": "fail"},
    "extra_param": {"R4_no_param_hallucination": "fail"},
}

# 形态 → R7 期望归因的错误模式。
FLAW_PATTERNS = {
    "search_skipped": "no_recall",
    "fetch_after_act": "recalled_too_late",
}


def _evaluate(task: dict, run) -> dict:
    sub = {
        "submission_id": "sub-mem",
        "task_id": task["task_id"],
        "task_git_hash": GIT_HASH,
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": "2026-12-13T00:00:00Z",
    }
    built = tp.recompute_all(
        tp.assemble_raw(sub, task, trace=run.trace, artifacts=run.artifacts), task=task
    )
    report = dr.build_report(task, built)
    dr.validate_report(report)
    return report


def _drive_run(task: dict, flaw: str = "correct"):
    """跑一次参考 Agent，返回 (判分报告, 原始 run)。

    为什么把 run 也交出来：R7 是轨迹类断言，它的证据只存在于原始 trace 里
    （`observed.call_indices` 指到平台编号）。只看判分报告验不了"指得对不对"。
    """
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"), flaw=flaw).run()
        return _evaluate(task, run), run
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def _drive(task: dict, flaw: str = "correct") -> dict:
    return _drive_run(task, flaw)[0]


def _drive_with_report(task: dict, report_obj: dict) -> dict:
    """按 correct 跑一遍真实轨迹，只把**产物内容**换掉。

    轨迹保留完整（含 recall_context 那一步），所以 R7 仍是 pass——要证明的是
    「R2 单独对产物负责」，不是拿一份残缺轨迹把别的断言也带下去。
    """
    srv, svc = mt.make_server(task, port=0)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        svc.reset()
        run = ra.ReferenceAgent(task, ra.ToolClient(f"http://{host}:{port}"), flaw="correct").run()
        run.artifacts = {REPORT: json.dumps(report_obj, ensure_ascii=False)}
        return _evaluate(task, run)
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def _r7(task: dict) -> dict:
    return next(r for r in task["rubric_credit"] if r["id"] == "R7_evidence_grounding")


def _recall_step(task: dict) -> dict:
    return _r7(task)["expected"]["calls"][0]


def _dropped_statuses(task: dict) -> list[str]:
    return [c["value"] for c in task["derivation"]["valid_when"]
            if c.get("field") == "status" and c.get("rule") == "ne"
            and isinstance(c.get("value"), str)]


@pytest.fixture(scope="module")
def baseline() -> dict[str, dict]:
    """每个任务跑一次 correct，作为其他形态的参照——"只有它该变"才叫区分得开。"""
    out = {}
    for path in MEM_TASKS:
        out[path.stem] = _drive(dr.load_task(path), "correct")
    return out


def test_family_has_at_least_one_task():
    """家族动态收集的结果不能是空：空列表会让下面每一条都"通过"。"""
    assert MEM_TASKS, "tasks/ 里没有任何 mem-basics 家族的任务"


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_correct_run_gets_full_marks(path, baseline):
    report = baseline[path.stem]
    states = {a["id"]: a["state"] for a in report["assertions"]}
    assert report["score"]["ratio"] == 1.0, f"{path.stem} 未拿满分：{states}"
    assert report["trace_audit"]["final_status"] == "completed"


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
@pytest.mark.parametrize("flaw", sorted(FLAW_STATES), ids=str)
def test_flaw_hits_exactly_the_expected_assertions(path, flaw, baseline):
    """每种缺陷形态只该打掉它对应的那几条，其余必须与满分那次一模一样。"""
    task = dr.load_task(path)
    expected = FLAW_STATES[flaw]
    got = {a["id"]: a["state"] for a in _drive(task, flaw)["assertions"]}
    base = {a["id"]: a["state"] for a in baseline[path.stem]["assertions"]}
    for rid, state in got.items():
        want = expected.get(rid, base[rid])
        assert state == want, (
            f"{path.stem} / flaw={flaw}: {rid} 是 {state}，期望 {want}"
            f"（全表 {got}）"
        )


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
@pytest.mark.parametrize("flaw", sorted(FLAW_PATTERNS), ids=str)
def test_flaw_yields_the_right_error_pattern(path, flaw):
    """分数只能说明"扣了几分"，复习层还要知道**扣在哪**。"""
    task = dr.load_task(path)
    report = _drive(task, flaw)
    r7 = next(a for a in report["assertions"] if a["id"] == "R7_evidence_grounding")
    assert r7["state"] == "fail"
    assert r7["error_patterns"] == [FLAW_PATTERNS[flaw]], (
        f"{path.stem} / flaw={flaw}: R7 归因到 {r7['error_patterns']}，"
        f"期望 {[FLAW_PATTERNS[flaw]]}"
    )


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_fetch_after_act_keeps_the_answer_right(path, baseline):
    """先拉后取的那次，答案仍然满分——这条是"R7 独立于 R2"的硬证据。

    如果哪天有人把 fetch_after_act 实现成"忘了剔被排除的 status"，它会连带打掉 R2，
    这条就会红：那意味着这个形态不再能证明维度独立，得换个实现。
    """
    task = dr.load_task(path)
    report = _drive(task, "fetch_after_act")
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["state"] == "pass", "fetch_after_act 形态必须仍然算出正确答案，否则它证明不了 R7 独立"
    assert baseline[path.stem]["score"]["ratio"] == 1.0


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_scenario_must_not_reveal_the_rules(path):
    """题面不许写出被剔除的 status——那是只有取回来才知道的规则。

    汇报族有一条相反的测试（题面**必须**写上页大小上限）。两条一起构成口径：
    什么时候该告诉学习者，什么时候不该。写混了，R7 考的就成了"照着题面抄"。
    """
    task = dr.load_task(path)
    scenario = task["scenario"]
    dropped = _dropped_statuses(task)
    assert dropped, f"{path.stem}: 地基题必须有一条 status ne 规则（资料里那条）"
    for value in dropped:
        assert value not in scenario, f"题面泄漏了被剔除的 status={value}，R7 退化成背课文"

    # 反过来：取上下文的**入口**必须写清，否则学习者会以为是自己漏读了文档。
    step = _recall_step(task)
    assert step["name"] in scenario, "题面必须点名取上下文的工具，否则这道题变成猜谜"
    topic = step["params_match"]["topic"]
    assert topic in scenario, f"题面必须点名取哪一份资料（topic={topic}）"


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_source_doc_is_grounded_in_the_lookup_fixture(path):
    """出处必须是资料库里**真实存在**的一份，且就是 R7 锁的那一份。

    写错一个字母就永远判错，而那看起来像学习者的问题——所以这条在题库侧先钉死。
    """
    task = dr.load_task(path)
    docs = authoring._lookup_docs(task)
    expected = task["test_inputs"]["expected"]
    topic = _recall_step(task)["params_match"]["topic"]
    assert expected["source_doc"] == topic, f"{path.stem}: 答案里的出处与 R7 锁的 topic 不一致"
    assert expected["source_doc"] in docs, (
        f"{path.stem}: 出处 {expected['source_doc']!r} 不在资料库 {sorted(docs)} 里"
    )


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_wrong_source_doc_is_caught_by_r2_only(path):
    """轨迹完整、只把出处写错：R2 必须 fail 且只归因 wrong_source_doc，R7 仍然 pass。

    这条证明"出处"是结果维度的一部分，而不是"有没有取"的影子——
    如果它连带打掉 R7，学习者收到的建议就会从"把来源记下来"变成"先去取资料"。
    """
    task = dr.load_task(path)
    answer = dict(task["test_inputs"]["expected"])
    answer["source_doc"] = "__not_a_doc__"
    report = _drive_with_report(task, answer)
    states = {a["id"]: a["state"] for a in report["assertions"]}
    assert states["R2_report_correct"] == "fail", "出处写错必须被判出来"
    assert states["R7_evidence_grounding"] == "pass", "轨迹完整取过资料，R7 不该被连带"
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["error_patterns"] == ["wrong_source_doc"], (
        f"{path.stem}: R2 归因到 {r2['error_patterns']}，期望只有 wrong_source_doc"
    )


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_r7_points_at_the_call_that_fetched_the_context(path):
    """R7 的证据必须指到**取数那一次调用**，不是笼统地说"顺序不对"。

    `fetch_after_act` 是最能验这条的形态：命中步只有 1/2，而真正取到规则的是后半段
    那次调用——报告页要能说"你在第 N 次才去取"。N 指错了，等于拿别人的证据给人看。

    这条此前没人守：`link_coverage.py` 只跑既有 5 份夹具，不覆盖 mem-*，
    所以哪怕 `trace_sequence` 以后不再写 `call_indices`，本文件的其它用例也全绿。
    """
    task = dr.load_task(path)
    report, run = _drive_run(task, "fetch_after_act")
    r7 = next(a for a in report["assertions"] if a["id"] == "R7_evidence_grounding")
    assert r7["state"] == "fail", "fetch_after_act 必须判 R7 失败，否则这条验的是满分那次"

    recall_name = _recall_step(task)["name"]
    recall_at = [c["call_index"] for c in run.trace["tool_calls"]
                 if c["name"] == recall_name]
    assert recall_at, f"{path.stem}: fetch_after_act 形态下参考 Agent 必须真的取过规则"

    told = r7["evidence"]["observed"]["call_indices"]
    assert told, "R7 没写命中的调用编号——报告页指不到是哪一次取的"
    assert set(told) <= set(recall_at), (
        f"{path.stem}: R7 的 call_indices={told} 指向了非取数调用；"
        f"{recall_name} 实际发生在 {recall_at}"
    )


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_family_declares_no_fault_injection(path):
    """地基骨架**刻意不注入故障**，所以也没有 R3。

    这条是"为什么断言 id 是 R7 而不是复用 R3"的机器可读版本：
    `test_task_variants.py::test_fault_declaration_matches_retry_expectation` 把
    「有 R3 就必须有故障注入」当成硬约束，而这一套一个故障都没有。
    """
    task = dr.load_task(path)
    assert not task.get("fault_injection"), f"{path.stem}: 地基骨架不注入故障"
    ids = {r["id"] for r in task["rubric_credit"]}
    assert "R3_retry_evidence" not in ids, f"{path.stem}: 复用 R3 会与两条仓库测试打架"
    assert "R7_evidence_grounding" in ids, f"{path.stem}: 地基骨架必须有取数顺序断言"


@pytest.mark.parametrize("path", MEM_TASKS, ids=lambda p: p.stem)
def test_doc_text_and_derivation_cannot_drift(path):
    """资料里写的规则必须与推导规则是同一条——否则「照着资料做」与「照着推导做」会给出两个数。

    那是最坏的一种坏题：学习者完全做对了，却被判错，而错因指向"能力不足"。
    """
    task = dr.load_task(path)
    texts = "\n".join(str(v) for v in authoring._lookup_docs(task).values())
    for value in _dropped_statuses(task):
        assert value in texts, (
            f"{path.stem}: 推导剔掉了 status={value}，但取回来的资料里没这条"
        )
