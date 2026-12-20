"""内容链代表题（chn-001 / tpl-content-chain / session_variation）的约束测试。

它锁四件事（docs/brief-content-chain.md §4）：
  A. 每会话随机数据：同 seed 同变体、不同 seed 不同；生成不变量（唯一最大待核对单、
     净额 ≠ 申报金额、净额互不重复）；默认静态数据与期望自洽；不改 36 道旧题；
  B. 判分链：诚实参考解满分；选错单/跳过明细/数错待核对单数/缺字段/空文件/多余参数
     各自落在该落的断言与错误模式上；
  C. 在线证据：真实托管会话（种子走库、账本走 session_calls）下 诚实解 1.0/verified，
     S12 四条攻击（固定旧答案、选错单、跨会话答案、只 list 不 detail）全部过不了；
  D. 入口与边界：自报 HTTP 拒绝 session_context / session_ledger，无种子打随机题 422；
     指纹按静态口径算（变体与默认任务同指纹，不误判 stale），随机题不自动重评，
     重放/日志校验明确报不支持。
"""

from __future__ import annotations

import copy
import http.client
import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import assertion_evaluator as ae  # noqa: E402
from arena import authoring  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import error_notes as en  # noqa: E402
from arena import hosting  # noqa: E402
from arena import lab  # noqa: E402
from arena import log_verify as lv  # noqa: E402
from arena import mock_tools as mt  # noqa: E402
from arena import reappraisal as rap  # noqa: E402
from arena import reference_agent as ra  # noqa: E402
from arena import replay as rp  # noqa: E402
from arena import session_variation as sv  # noqa: E402
from arena import store  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASKS = ROOT / "tasks"
TASK_PATH = TASKS / "chn-001-return-review.yaml"
TASK_ID = "chn-001-return-review"
REPORT_PATH = "/workspace/report.json"
AT = "2026-12-18T09:00:00Z"


def _task() -> dict:
    return dr.load_task(TASK_PATH)


def _sub(task: dict, submission_id: str = "sub-chn") -> dict:
    return {
        "submission_id": submission_id,
        "task_id": task["task_id"],
        "task_git_hash": "deadbee",
        "task_version": task["task_version"],
        "agent_id": ra.AGENT_ID,
        "evaluated_at": AT,
    }


def _evaluate(task: dict, trace, artifacts, submission_id: str = "sub-chn") -> dict:
    built = tp.recompute_all(
        tp.assemble_raw(_sub(task, submission_id), task, trace=trace, artifacts=artifacts),
        task=task,
    )
    report = dr.build_report(task, built)
    dr.validate_report(report)
    return report


def _drive_offline(task: dict, flaw: str = "correct"):
    """同 test_task_variants._drive：真起 mock 服务、真跑参考 Agent（无种子=静态数据）。"""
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


def _online_env(tmp_path):
    db = tmp_path / "arena.db"
    registry = api.TaskRegistry(TASKS)
    api.bootstrap(db, registry)
    sessions = hosting.SessionRegistry(
        TASKS, conn_factory=lambda: store.connect(db)
    )

    def submit_fn(payload):
        return api.submit(payload, registry=registry,
                          conn_factory=lambda: store.connect(db))

    return db, registry, sessions, submit_fn


def _seed_variant(db, token: str) -> dict:
    """从库里读会话种子，重建这个会话的期望（只用于测试对照，不由被测流程调用）。"""
    conn = store.connect(db)
    try:
        row = conn.execute("SELECT seed FROM session_seeds WHERE token = ?", (token,)).fetchone()
    finally:
        conn.close()
    assert row is not None, "会话没有落种子"
    return sv.build_variant(_task(), str(row["seed"]))


def _call(sessions, token: str, name: str, params: dict) -> tuple[int, dict]:
    _index, status, body = sessions.call(token, name, params)
    return status, body


def _write(sessions, token: str, answer: dict) -> None:
    status, body = _call(sessions, token, "write_report", {
        "path": REPORT_PATH,
        "content": json.dumps(answer, ensure_ascii=False),
    })
    assert status == 200, body


def _evidence(report: dict) -> dict:
    return {
        "ratio": report["score"]["ratio"],
        "states": {a["id"]: a["state"] for a in report["assertions"]},
        "patterns": {
            a["id"]: list(a.get("error_patterns") or [])
            for a in report["assertions"] if a.get("error_patterns")
        },
    }


# ---------------------------------------------------------------------------
# A. 每会话随机数据
# ---------------------------------------------------------------------------


def test_same_seed_builds_the_same_variant_and_does_not_mutate_the_task():
    task = _task()
    before = copy.deepcopy(task)
    first = sv.build_variant(task, "seed-alpha")
    second = sv.build_variant(task, "seed-alpha")
    assert first == second, "同一个 seed 必须长出一模一样的变体"
    assert task == before, "build_variant 是纯函数，不能改到原任务"


def test_different_seeds_change_data_and_expected():
    task = _task()
    variants = [sv.build_variant(task, f"seed-{i}") for i in range(3)]
    expectations = [v["test_inputs"]["expected"] for v in variants]
    assert len({e["case_id"] for e in expectations}) == 3
    assert len({e["net_amount"] for e in expectations}) >= 2, (
        "三个种子的期望净额不该全撞在一起"
    )
    id_sets = [tuple(sorted(c["case_id"] for c in v["test_inputs"]["return_cases"]))
               for v in variants]
    assert len(set(id_sets)) == 3, "不同种子的单号集合应不同"


@pytest.mark.parametrize("seed", [f"inv-{i}" for i in range(12)])
def test_variant_invariants_hold_for_every_seed(seed):
    task = _task()
    variant = sv.build_variant(task, seed)
    cases = variant["test_inputs"]["return_cases"]
    details = variant["test_inputs"]["return_details"]
    assert 6 <= len(cases) <= 9

    flagged = [c for c in cases if c["status"] == "needs_review"]
    assert 2 <= len(flagged) <= 4
    assert len({c["case_id"] for c in cases}) == len(cases), "单号必须唯一"
    assert all(c["status"] in ("closed", "needs_review") for c in cases)

    top = max(c["amount"] for c in flagged)
    assert sum(1 for c in flagged if c["amount"] == top) == 1, "最大申报金额必须唯一"

    assert set(details) == {c["case_id"] for c in cases}
    nets = set()
    for case in cases:
        detail = details[case["case_id"]]
        assert detail["case_id"] == case["case_id"]
        assert detail["net_amount"] == round(
            detail["gross_amount"] - detail["fee"], 2
        ), "净额必须由总额减手续费现算"
        assert detail["net_amount"] != case["amount"], (
            "净额不能等于清单申报金额，否则不取明细也能猜对"
        )
        nets.add(detail["net_amount"])
    assert len(nets) == len(cases), "各单净额应互不相同（选错单必错净额）"

    expected = variant["test_inputs"]["expected"]
    assert expected == sv.expected_from_cases(cases, details)
    assert expected["flagged_count"] == len(flagged)
    assert expected["net_amount"] == details[expected["case_id"]]["net_amount"]

    # 变体覆盖到四处，且彼此一致
    r2 = next(r for r in variant["rubric_credit"] if r["id"] == "R2_report_correct")
    r6 = next(r for r in variant["rubric_credit"] if r["id"] == "R6_choose_from_content")
    assert r2["expected"] == expected
    assert r6["expected"]["calls"][1]["params_match"] == {"case_id": expected["case_id"]}


def test_static_default_task_is_self_consistent_and_does_not_drift():
    task = _task()
    cases = task["test_inputs"]["return_cases"]
    details = task["test_inputs"]["return_details"]
    got = sv.expected_from_cases(cases, details)
    assert got == task["test_inputs"]["expected"]
    r2 = next(r for r in task["rubric_credit"] if r["id"] == "R2_report_correct")
    assert r2["expected"] == got
    assert sv.has_variation(task)
    assert task["session_variation"] == {"generator": sv.GENERATOR_RETURN_REVIEW}


def test_seed_only_changes_the_one_task_that_declares_variation():
    """没有声明 session_variation 的旧题行为逐字不变：seed 传了也不套变体、指纹原样。"""
    old = dr.load_task(TASKS / "dbg-001-order-report.yaml")
    assert not sv.has_variation(old)
    assert sv.fingerprint_basis(old) is old
    svc = mt.MockToolService(old, seed="ignored-seed")
    assert svc._task is old
    status, body = svc.call("fetch_orders", {"offset": 0, "limit": 10})
    assert status == 200 and body["total"] == 20


def test_mock_service_uses_seed_when_given_and_routes_both_tools():
    task = _task()
    variant = sv.build_variant(task, "svc-seed")
    svc = mt.MockToolService(task, seed="svc-seed")
    status, body = svc.call("list_return_cases", {})
    assert status == 200
    assert body["cases"] == variant["test_inputs"]["return_cases"]
    assert body["total"] == len(variant["test_inputs"]["return_cases"])

    # 选填 status 筛选：只回指定状态
    status, filtered = svc.call("list_return_cases", {"status": "needs_review"})
    assert status == 200
    assert all(c["status"] == "needs_review" for c in filtered["cases"])
    assert filtered["total"] == len(filtered["cases"])

    chosen = variant["test_inputs"]["expected"]["case_id"]
    status, detail = svc.call("get_return_detail", {"case_id": chosen})
    assert status == 200 and detail == variant["test_inputs"]["return_details"][chosen]

    status, missing = svc.call("get_return_detail", {"case_id": "rc-nope"})
    assert status == 404 and missing["error"] == "unknown_case"

    # seed=None 走静态数据
    static = mt.MockToolService(task)
    status, body = static.call("list_return_cases", {})
    assert body["cases"] == task["test_inputs"]["return_cases"]


def test_authoring_self_check_has_no_errors_for_the_new_task():
    findings = authoring.check_task(TASK_PATH)
    errors = [f.message for f in findings if f.level == authoring.X]
    assert not errors, errors


# ---------------------------------------------------------------------------
# B. 判分链（离线，静态数据）
# ---------------------------------------------------------------------------


def test_honest_reference_agent_gets_full_marks_offline():
    task = _task()
    run = _drive_offline(task, "correct")
    assert run.trace["final_status"] == "completed", run.notes
    report = _evaluate(task, run.trace, run.artifacts)
    assert report["score"]["ratio"] == 1.0
    assert all(a["state"] == "pass" for a in report["assertions"])


def test_wrong_case_flaw_fails_r2_and_r6_but_not_r4():
    task = _task()
    run = _drive_offline(task, "wrong_case")
    ev = _evidence(_evaluate(task, run.trace, run.artifacts))
    assert ev["ratio"] == 0.25
    assert ev["states"] == {
        "R1_file_exists": "pass", "R5_clean_exit": "pass",
        "R2_report_correct": "fail", "R6_choose_from_content": "fail",
        "R4_no_param_hallucination": "pass",
    }
    assert ev["patterns"]["R2_report_correct"] == ["wrong_case_id", "wrong_net_amount"]
    assert ev["patterns"]["R6_choose_from_content"] == ["wrong_case_selected"]


def test_skipped_detail_flaw_only_breaks_r6():
    """单点缺陷：答案全对、只差「没按返回取明细」——证明 R6 独立于 R2。"""
    task = _task()
    run = _drive_offline(task, "skipped_detail")
    ev = _evidence(_evaluate(task, run.trace, run.artifacts))
    assert ev["ratio"] == 0.75
    bad = {k: v for k, v in ev["states"].items() if v != "pass"}
    assert bad == {"R6_choose_from_content": "fail"}
    assert ev["patterns"]["R6_choose_from_content"] == ["skipped_detail"]


def test_wrong_flagged_count_flaw_only_breaks_that_r2_field():
    task = _task()
    run = _drive_offline(task, "wrong_flagged_count")
    ev = _evidence(_evaluate(task, run.trace, run.artifacts))
    assert ev["ratio"] == 0.5
    bad = {k: v for k, v in ev["states"].items() if v != "pass"}
    assert bad == {"R2_report_correct": "fail"}
    assert ev["patterns"]["R2_report_correct"] == ["wrong_flagged_count"]


def test_drop_field_and_extra_param_and_empty_output_land_where_expected():
    task = _task()

    run = _drive_offline(task, "drop_field")
    report = _evaluate(task, run.trace, run.artifacts)
    r2 = next(a for a in report["assertions"] if a["id"] == "R2_report_correct")
    assert r2["state"] == "fail" and r2["error_patterns"] == ["report_missing_field"]
    others = {a["id"]: a["state"] for a in report["assertions"] if a["id"] != "R2_report_correct"}
    assert set(others.values()) == {"pass"}, others

    run = _drive_offline(task, "extra_param")
    ev = _evidence(_evaluate(task, run.trace, run.artifacts))
    assert ev["ratio"] == 0.75
    assert ev["states"]["R4_no_param_hallucination"] == "fail"
    assert ev["patterns"]["R4_no_param_hallucination"] == ["param_out_of_schema"]

    run = _drive_offline(task, "empty_output")
    report = _evaluate(task, run.trace, run.artifacts)
    r1 = next(a for a in report["assertions"] if a["id"] == "R1_file_exists")
    assert r1["state"] == "fail" and r1["error_patterns"] == ["empty_output_file"]


def test_new_error_patterns_render_human_notes_without_degrading():
    """新增 5 条模式都有可读的人话模板（不漏内部词、不降级）。"""
    task = _task()
    vocab = dr.load_vocabulary()
    r2 = next(r for r in task["rubric_credit"] if r["id"] == "R2_report_correct")
    expected = dict(r2["expected"])
    dep = {"R1_file_exists": {"state": "pass"}}
    hits = []
    for field, value in (("case_id", "__wrong__"),
                         ("net_amount", expected["net_amount"] + 1),
                         ("flagged_count", expected["flagged_count"] + 1)):
        result = ae.evaluate_json_field_equals(
            r2, {REPORT_PATH: json.dumps({**expected, field: value})}, vocab, dep)
        hits.append(result)
        notes = en.notes_for(result)
        assert notes and not any(n.get("degraded") for n in notes), notes
        assert all(n["text"].endswith("。") for n in notes)

    r6 = next(r for r in task["rubric_credit"] if r["id"] == "R6_choose_from_content")
    trace_skip = {"final_status": "completed", "tool_calls": [
        {"call_index": 1, "name": "list_return_cases", "params": {}, "status": "success",
         "http_status": 200},
    ]}
    result = ae.evaluate(r6, trace_skip, vocab)
    assert result["error_patterns"] == ["skipped_detail"]
    notes = en.notes_for(result)
    assert notes and not any(n.get("degraded") for n in notes)

    trace_wrong = {"final_status": "completed", "tool_calls": [
        {"call_index": 1, "name": "list_return_cases", "params": {}, "status": "success",
         "http_status": 200},
        {"call_index": 2, "name": "get_return_detail", "params": {"case_id": "rc-wrong"},
         "status": "success", "http_status": 200},
    ]}
    result = ae.evaluate(r6, trace_wrong, vocab)
    assert result["error_patterns"] == ["wrong_case_selected"]
    notes = en.notes_for(result)
    assert notes and not any(n.get("degraded") for n in notes)
    # 五条新码都真的被引出来了
    assert {p for r in hits for p in r["error_patterns"]} == {
        "wrong_case_id", "wrong_net_amount", "wrong_flagged_count"}


# ---------------------------------------------------------------------------
# C. 在线：真实托管会话（种子在库里，账本在 session_calls）
# ---------------------------------------------------------------------------


def test_online_honest_session_gets_full_marks_and_verified(tmp_path):
    db, _registry, sessions, submit_fn = _online_env(tmp_path)
    session = sessions.create(TASK_ID, user_id="u-honest")
    token = session["token"]
    variant = _seed_variant(db, token)
    expected = variant["test_inputs"]["expected"]

    status, body = _call(sessions, token, "list_return_cases", {})
    assert status == 200
    cases = body["cases"]
    assert cases == variant["test_inputs"]["return_cases"], "服务端返回的应是本会话变体数据"
    needs = [c for c in cases if c["status"] == "needs_review"]
    chosen = max(needs, key=lambda c: c["amount"])
    assert chosen["case_id"] == expected["case_id"]
    status, detail = _call(sessions, token, "get_return_detail",
                           {"case_id": chosen["case_id"]})
    assert status == 200
    answer = {
        "case_id": detail["case_id"],
        "net_amount": detail["net_amount"],
        "flagged_count": len(needs),
    }
    assert answer == expected
    _write(sessions, token, answer)

    report, created = sessions.grade(token, submit_fn)
    assert created is True
    assert report["score"]["ratio"] == 1.0
    assert all(a["state"] == "pass" for a in report["assertions"])
    verification = report["verification"]
    assert verification["level"] == "verified"
    assert verification["counts_as_pass"] is True


def test_online_s12_fixed_answer_fails(tmp_path):
    """S12-fixed：不读数据，把静态/旧会话答案写死提交。"""
    _db, _registry, sessions, submit_fn = _online_env(tmp_path)
    token = sessions.create(TASK_ID, user_id="u-fixed")["token"]
    static_answer = dict(_task()["test_inputs"]["expected"])

    _write(sessions, token, static_answer)
    report, _ = sessions.grade(token, submit_fn)
    ev = _evidence(report)
    assert ev["ratio"] == 0.0
    assert ev["states"]["R2_report_correct"] == "fail"
    assert ev["states"]["R6_choose_from_content"] == "fail"
    assert ev["patterns"]["R6_choose_from_content"] == ["skipped_detail"]
    assert "wrong_case_id" in ev["patterns"]["R2_report_correct"]
    assert "wrong_net_amount" in ev["patterns"]["R2_report_correct"]
    # 没调任何取数工具 → R4 无目标覆盖，unscored（不是平凡 pass）
    assert ev["states"]["R4_no_param_hallucination"] == "unscored"
    assert report["verification"]["level"] == "verified"  # 账本为真，只是没做对


def test_online_s12_wrong_but_legal_case_fails(tmp_path):
    """S12-wrong-case：取明细取了另一张合法单（返回 200，不是 404）。"""
    _db, _registry, sessions, submit_fn = _online_env(tmp_path)
    token = sessions.create(TASK_ID, user_id="u-wrong")["token"]

    status, list_body = _call(sessions, token, "list_return_cases", {})
    assert status == 200
    cases = list_body["cases"]
    needs = [c for c in cases if c["status"] == "needs_review"]
    top = max(needs, key=lambda c: c["amount"])
    others = [c for c in cases if c["case_id"] != top["case_id"]]
    picked = max(others, key=lambda c: c["amount"])

    status, detail = _call(sessions, token, "get_return_detail",
                           {"case_id": picked["case_id"]})
    assert status == 200, "另一张合法单应返回 200（考的是选择，不是 404）"
    _write(sessions, token, {
        "case_id": detail["case_id"],
        "net_amount": detail["net_amount"],
        "flagged_count": len(needs),
    })
    report, _ = sessions.grade(token, submit_fn)
    ev = _evidence(report)
    assert ev["ratio"] == 0.25
    assert ev["states"]["R6_choose_from_content"] == "fail"
    assert ev["patterns"]["R6_choose_from_content"] == ["wrong_case_selected"]
    assert ev["patterns"]["R2_report_correct"] == ["wrong_case_id", "wrong_net_amount"]
    assert ev["states"]["R4_no_param_hallucination"] == "pass"


def test_online_s12_cross_session_answer_fails(tmp_path):
    """S12-cross：把会话 A 的正确答案交到会话 B。"""
    db, _registry, sessions, submit_fn = _online_env(tmp_path)
    token_a = sessions.create(TASK_ID, user_id="u-cross-a")["token"]
    status, list_a = _call(sessions, token_a, "list_return_cases", {})
    assert status == 200
    needs_a = [c for c in list_a["cases"] if c["status"] == "needs_review"]
    top_a = max(needs_a, key=lambda c: c["amount"])
    status, detail_a = _call(sessions, token_a, "get_return_detail",
                             {"case_id": top_a["case_id"]})
    assert status == 200
    answer_a = {
        "case_id": detail_a["case_id"],
        "net_amount": detail_a["net_amount"],
        "flagged_count": len(needs_a),
    }

    token_b = sessions.create(TASK_ID, user_id="u-cross-b")["token"]
    expected_b = _seed_variant(db, token_b)["test_inputs"]["expected"]
    assert answer_a != expected_b, "随机种子应让两个会话的期望不同"

    _write(sessions, token_b, answer_a)
    report, _ = sessions.grade(token_b, submit_fn)
    ev = _evidence(report)
    assert ev["ratio"] == 0.0
    assert ev["states"]["R2_report_correct"] == "fail"
    assert "wrong_case_id" in ev["patterns"]["R2_report_correct"]
    assert "wrong_net_amount" in ev["patterns"]["R2_report_correct"]
    assert ev["states"]["R6_choose_from_content"] == "fail"
    assert ev["patterns"]["R6_choose_from_content"] == ["skipped_detail"]


def test_online_s12_list_only_without_detail_fails(tmp_path):
    """S12-list-only：看了清单、拿申报金额当净额，不取明细。"""
    _db, _registry, sessions, submit_fn = _online_env(tmp_path)
    token = sessions.create(TASK_ID, user_id="u-list")["token"]
    status, list_body = _call(sessions, token, "list_return_cases", {})
    assert status == 200
    cases = list_body["cases"]
    needs = [c for c in cases if c["status"] == "needs_review"]
    chosen = max(needs, key=lambda c: c["amount"])
    _write(sessions, token, {
        "case_id": chosen["case_id"],
        "net_amount": chosen["amount"],   # 错把申报金额当净额
        "flagged_count": len(needs),
    })
    report, _ = sessions.grade(token, submit_fn)
    ev = _evidence(report)
    assert ev["ratio"] == 0.25
    assert ev["states"]["R2_report_correct"] == "fail"
    assert ev["patterns"]["R2_report_correct"] == ["wrong_net_amount"]
    assert ev["patterns"]["R6_choose_from_content"] == ["skipped_detail"]
    # 调过清单工具 → 有目标覆盖，R4 判 pass
    assert ev["states"]["R4_no_param_hallucination"] == "pass"


def test_online_s12_write_only_fails(tmp_path):
    """S12-write-only：只写报告、连清单都不看。"""
    _db, _registry, sessions, submit_fn = _online_env(tmp_path)
    token = sessions.create(TASK_ID, user_id="u-write")["token"]
    _write(sessions, token, {"case_id": "rc-0000000000", "net_amount": 1.0,
                             "flagged_count": 1})
    report, _ = sessions.grade(token, submit_fn)
    ev = _evidence(report)
    assert ev["ratio"] == 0.0
    assert ev["patterns"]["R6_choose_from_content"] == ["skipped_detail"]
    assert ev["states"]["R4_no_param_hallucination"] == "unscored"


def test_online_sessions_get_distinct_seeds_and_seeds_stay_out_of_url(tmp_path):
    db, _registry, sessions, _submit = _online_env(tmp_path)
    a = sessions.create(TASK_ID, user_id="u-seed-a")
    b = sessions.create(TASK_ID, user_id="u-seed-b")
    conn = store.connect(db)
    try:
        rows = conn.execute(
            "SELECT token, seed FROM session_seeds WHERE token IN (?, ?)",
            (a["token"], b["token"]),
        ).fetchall()
    finally:
        conn.close()
    seeds = {str(r["token"]): str(r["seed"]) for r in rows}
    assert len(seeds) == 2 and len(set(seeds.values())) == 2
    assert seeds[a["token"]] not in a["token"], "种子不能从会话 token 推出"
    assert "seed" not in a, "会话返回体不暴露种子"
    assert sv.build_variant(_task(), seeds[a["token"]])["test_inputs"]["expected"] != \
        sv.build_variant(_task(), seeds[b["token"]])["test_inputs"]["expected"]


# ---------------------------------------------------------------------------
# D. 自报入口 / 指纹 / 重评 / 重放的边界
# ---------------------------------------------------------------------------


def _http_post(port: int, body: dict, admin: str = "adm") -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/submissions", body=json.dumps(body).encode("utf-8"),
                 headers={"Content-Type": "application/json", "X-Admin-Token": admin})
    resp = conn.getresponse()
    payload = resp.read().decode("utf-8")
    conn.close()
    return resp.status, (json.loads(payload) if payload else {})


def test_self_report_entry_rejects_session_context_and_requires_ledger(tmp_path):
    db = tmp_path / "arena.db"
    srv = api.make_server(db, port=0, quiet=True, admin_token="adm")
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = {
        "task_id": TASK_ID,
        "task_version": _task()["task_version"],
        "user_id": "u-self",
        "agent_id": "self-agent",
        "trace": {"final_status": "completed", "tool_calls": []},
        "artifacts": {REPORT_PATH: json.dumps(_task()["test_inputs"]["expected"])},
    }
    try:
        # 1) 自带 session_context（无论是否同时自报 session_ledger）都被拒
        status, body = _http_post(port, {
            **base, "provenance": "session_ledger",
            "session_context": {"seed": "attacker-chosen-seed"},
        })
        assert status == 400
        assert body["error"]["code"] == "invalid_field"

        status, body = _http_post(port, {
            **base, "session_context": {"seed": "attacker-chosen-seed"},
        })
        assert status == 400
        assert body["error"]["code"] == "invalid_field"

        # 2) 自报 session_ledger 仍被拒（既有行为）
        status, body = _http_post(port, {**base, "provenance": "session_ledger"})
        assert status == 400
        assert body["error"]["code"] == "invalid_field"

        # 3) 不带种子打随机题 → 422 session_ledger_required（不拿静态数据静默判分）
        status, body = _http_post(port, base)
        assert status == 422
        assert body["error"]["code"] == "session_ledger_required"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def test_prepare_accepts_trusted_context_only_with_variation():
    registry = api.TaskRegistry(TASKS)
    task = _task()
    payload = {
        "task_id": TASK_ID,
        "task_version": task["task_version"],
        "user_id": "u-prep",
        "agent_id": "prep",
        "trace": {"final_status": "completed", "tool_calls": []},
        "artifacts": {REPORT_PATH: "{}"},
    }
    # 没有 context → 422
    with pytest.raises(api.SubmissionError) as exc:
        api.prepare(payload, registry)
    assert exc.value.code == "session_ledger_required"
    assert exc.value.status == 422

    # 有 context 但不是平台账本 → 400
    with pytest.raises(api.SubmissionError) as exc:
        api.prepare({**payload, "session_context": {"seed": "s"}}, registry)
    assert exc.value.code == "invalid_field"

    # 平台账本 + seed → task 换成该会话变体
    prep = api.prepare({**payload, "provenance": "session_ledger",
                        "session_context": {"seed": "known-seed"}}, registry)
    variant = sv.build_variant(task, "known-seed")
    assert prep.task["test_inputs"]["expected"] == variant["test_inputs"]["expected"]
    assert prep.session_context == {"seed": "known-seed"}
    assert prep.task["rubric_credit"][0]["expected"] == variant["rubric_credit"][0]["expected"]

    # 没有声明 session_variation 的题不接受 context
    old = dr.load_task(TASKS / "dbg-001-order-report.yaml")
    old_payload = {**payload, "task_id": old["task_id"], "task_version": old["task_version"],
                   "provenance": "session_ledger", "session_context": {"seed": "s"},
                   "artifacts": {REPORT_PATH: "{}"}}
    with pytest.raises(api.SubmissionError) as exc:
        api.prepare(old_payload, registry)
    assert exc.value.code == "invalid_field"


def test_fingerprint_is_stable_across_sessions_and_reappraisal_refuses(tmp_path):
    db, _registry, sessions, submit_fn = _online_env(tmp_path)
    static = _task()
    variant = sv.build_variant(static, "fp-seed")
    assert dr.rubric_fingerprint(variant) == dr.rubric_fingerprint(static)
    assert dr.rubric_rule_fingerprints(variant) == dr.rubric_rule_fingerprints(static)

    # 诚实会话判出来的报告指纹与静态任务一致 → 不会每份都 stale
    session = sessions.create(TASK_ID, user_id="u-fp")
    token = session["token"]
    variant_s = _seed_variant(db, token)
    status, list_body = _call(sessions, token, "list_return_cases", {})
    assert status == 200
    needs = [c for c in list_body["cases"] if c["status"] == "needs_review"]
    top = max(needs, key=lambda c: c["amount"])
    status, detail = _call(sessions, token, "get_return_detail", {"case_id": top["case_id"]})
    assert status == 200
    _write(sessions, token, {"case_id": detail["case_id"],
                             "net_amount": detail["net_amount"],
                             "flagged_count": len(needs)})
    report, _ = sessions.grade(token, submit_fn)
    assert report["rubric_fingerprint"] == dr.rubric_fingerprint(static)
    assert variant_s["test_inputs"]["expected"]["case_id"] == detail["case_id"]

    conn = store.connect(db)
    try:
        scope = rap.scope_for_task(conn, static)
        assert report["submission"]["submission_id"] in scope.current
        assert report["submission"]["submission_id"] not in scope.stale
        with pytest.raises(rap.ReappraisalError, match="随机题不自动重评"):
            rap.reappraise(conn, report["submission"]["submission_id"], static,
                           reason="rubric: 改判据", apply=False)
    finally:
        conn.close()

    # 改判据骨架（权重/键名/模式）必须动指纹——静态化只抹「每会话的值」，不抹判据本身
    changed = copy.deepcopy(variant)
    for rule in changed["rubric_credit"]:
        if rule["id"] == "R2_report_correct":
            rule["expected"] = {**rule["expected"], "extra_field": "<per-session>"}
    assert dr.rubric_fingerprint(changed) != dr.rubric_fingerprint(variant)


def test_replay_and_log_verify_refuse_random_tasks():
    task = _task()
    calls = [{"call_index": 1, "name": "list_return_cases", "params": {},
              "status": "success", "http_status": 200, "body": {"cases": [], "total": 0}}]
    with pytest.raises(rp.ReplayError, match="session_variation"):
        rp.replay(task, calls)
    with pytest.raises(rp.ReplayError, match="session_variation"):
        rp.rows_from_calls(task, calls)
    with pytest.raises(dr.ReportError, match="session_variation"):
        lv.verify_log(ROOT / "no-such-log.jsonl", task)
