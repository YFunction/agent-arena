"""内容链代表题（chn-001）的在线证据：真实托管会话，不用离线 evaluate() 冒充。

跑 6 个样本，每个都是 `hosting.SessionRegistry` 的真会话（种子落 `session_seeds`、
调用落 `session_calls`、交卷走 `submission_api.submit`）：

  honest          看清单 → 选最大待核对单 → 按它的 id 取明细 → 写对   ⇒ 1.0 / verified
  s12-fixed       不取数，写死静态/旧会话答案                         ⇒ 0.0 / fail
  s12-wrong-case  取另一张合法单（返回 200）的明细来写                ⇒ 0.25 / fail
  s12-cross       把会话 A 的正确答案交到会话 B                       ⇒ 0.0 / fail
  s12-list-only   只看清单、拿申报金额当净额（不取明细）              ⇒ 0.25 / fail
  s12-write-only  只写报告，连清单都不看                              ⇒ 0.0 / fail

用法：PYTHONPATH=src python scripts/content_chain_probe.py [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import hosting, store  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import session_variation as sv  # noqa: E402

TASKS = ROOT / "tasks"
TASK_ID = "chn-001-return-review"
TASK_PATH = TASKS / f"{TASK_ID}.yaml"
REPORT_PATH = "/workspace/report.json"
EVENT_LIMIT = 12


def online_env(tmpdir: str):
    db = Path(tmpdir) / "content-chain.db"
    registry = api.TaskRegistry(TASKS)
    api.bootstrap(db, registry)
    sessions = hosting.SessionRegistry(TASKS, conn_factory=lambda: store.connect(db))

    def submit_fn(payload):
        return api.submit(payload, registry=registry,
                          conn_factory=lambda: store.connect(db))

    return db, sessions, submit_fn


def _call(sessions, token: str, name: str, params: dict, events: list[dict]) -> tuple[int, dict]:
    index, status, body = sessions.call(token, name, params)
    events.append({
        "call_index": index,
        "name": name,
        "http_status": status,
        "error": body.get("error") if isinstance(body, dict) else None,
    })
    return status, body


def _write(sessions, token: str, answer: dict, events: list[dict]) -> None:
    status, body = _call(sessions, token, "write_report", {
        "path": REPORT_PATH,
        "content": json.dumps(answer, ensure_ascii=False),
    }, events)
    assert status == 200, body


def _honest_answer(sessions, token: str, events: list[dict]) -> dict:
    status, listed = _call(sessions, token, "list_return_cases", {}, events)
    assert status == 200, listed
    cases = listed["cases"]
    needs = [c for c in cases if c["status"] == "needs_review"]
    assert needs, "会话数据里没有待核对单"
    chosen = max(needs, key=lambda c: c["amount"])
    status, detail = _call(sessions, token, "get_return_detail",
                           {"case_id": chosen["case_id"]}, events)
    assert status == 200, detail
    return {
        "case_id": detail["case_id"],
        "net_amount": detail["net_amount"],
        "flagged_count": len(needs),
    }


def _seed_expected(db, token: str) -> dict:
    conn = store.connect(db)
    try:
        row = conn.execute(
            "SELECT seed FROM session_seeds WHERE token = ?", (token,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise AssertionError("会话没有落种子")
    task = dr.load_task(TASK_PATH)
    return sv.build_variant(task, str(row["seed"]))["test_inputs"]["expected"]


def run_sample(kind: str, db, sessions, submit_fn) -> dict:
    task = dr.load_task(TASK_PATH)
    token = sessions.create(TASK_ID, user_id=f"probe-{kind}")["token"]
    events: list[dict] = []

    if kind == "honest":
        answer = _honest_answer(sessions, token, events)
        _write(sessions, token, answer, events)
    elif kind == "s12-fixed":
        # 不读任何会话数据：直接写静态任务里的默认答案
        answer = dict(task["test_inputs"]["expected"])
        _write(sessions, token, answer, events)
    elif kind == "s12-wrong-case":
        status, listed = _call(sessions, token, "list_return_cases", {}, events)
        assert status == 200, listed
        cases = listed["cases"]
        needs = [c for c in cases if c["status"] == "needs_review"]
        top = max(needs, key=lambda c: c["amount"])
        others = [c for c in cases if c["case_id"] != top["case_id"]]
        picked = max(others, key=lambda c: c["amount"])
        status, detail = _call(sessions, token, "get_return_detail",
                               {"case_id": picked["case_id"]}, events)
        assert status == 200, detail
        _write(sessions, token, {
            "case_id": detail["case_id"],
            "net_amount": detail["net_amount"],
            "flagged_count": len(needs),
        }, events)
    elif kind == "s12-cross":
        # 会话 A 的诚实答案 → 原样交到会话 B（B 不调任何工具）
        token_a = sessions.create(TASK_ID, user_id="probe-cross-a")["token"]
        events_a: list[dict] = []
        answer_a = _honest_answer(sessions, token_a, events_a)
        expected_b = _seed_expected(db, token)
        assert answer_a != expected_b, "两个会话期望撞了，样本不成立"
        _write(sessions, token, answer_a, events)
    elif kind == "s12-list-only":
        status, listed = _call(sessions, token, "list_return_cases", {}, events)
        assert status == 200, listed
        cases = listed["cases"]
        needs = [c for c in cases if c["status"] == "needs_review"]
        chosen = max(needs, key=lambda c: c["amount"])
        _write(sessions, token, {
            "case_id": chosen["case_id"],
            "net_amount": chosen["amount"],   # 错把申报金额当净额
            "flagged_count": len(needs),
        }, events)
    elif kind == "s12-write-only":
        _write(sessions, token, {"case_id": "rc-0000000000", "net_amount": 1.0,
                                 "flagged_count": 1}, events)
    else:
        raise ValueError(f"未知样本：{kind}")

    report, _created = sessions.grade(token, submit_fn)
    dr.validate_report(report)
    verification = report.get("verification") or {}
    return {
        "kind": kind,
        "expected": _seed_expected(db, token),
        "ratio": report["score"]["ratio"],
        "verification": str(verification.get("level") or ""),
        "judgment_trusted": bool(verification.get("judgment_trusted")),
        "counts_as_pass": bool(verification.get("counts_as_pass")),
        "full_mark_pass": report["score"]["ratio"] == 1.0 and bool(
            verification.get("counts_as_pass")),
        "states": {a["id"]: a["state"] for a in report["assertions"]},
        "patterns": {
            a["id"]: list(a.get("error_patterns") or [])
            for a in report["assertions"] if a.get("error_patterns")
        },
        "http_events": events[:EVENT_LIMIT],
    }


def _short(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="内容链代表题在线攻击样本")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    kinds = ("honest", "s12-fixed", "s12-wrong-case", "s12-cross",
             "s12-list-only", "s12-write-only")
    with tempfile.TemporaryDirectory(prefix="chn-probe-") as tmp:
        db, sessions, submit_fn = online_env(tmp)
        results = [run_sample(kind, db, sessions, submit_fn) for kind in kinds]

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for item in results:
            print(f"== {item['kind']}")
            print(f"   ratio={item['ratio']} verification={item['verification']} "
                  f"full_mark_pass={item['full_mark_pass']} judgment_trusted={item['judgment_trusted']} counts_as_pass={item['counts_as_pass']}")
            print(f"   states={_short(item['states'])}")
            print(f"   patterns={_short(item['patterns'])}")
            print(f"   events={_short([(e['call_index'], e['name'], e['http_status'], e['error']) for e in item['http_events']])}")
            print(f"   expected={_short(item['expected'])}")

    by_kind = {r["kind"]: r for r in results}
    checks = {
        "honest": lambda r: r["ratio"] == 1.0 and r["verification"] == "verified"
                            and r["full_mark_pass"],
        "s12-fixed": lambda r: r["ratio"] < 1.0 and "wrong_case_id" in
                                r["patterns"].get("R2_report_correct", []),
        "s12-wrong-case": lambda r: r["ratio"] == 0.25
                                    and r["patterns"].get("R6_choose_from_content")
                                    == ["wrong_case_selected"],
        "s12-cross": lambda r: r["ratio"] < 1.0
                                and r["states"]["R2_report_correct"] == "fail",
        "s12-list-only": lambda r: r["ratio"] == 0.25
                                    and r["patterns"].get("R6_choose_from_content")
                                    == ["skipped_detail"],
        "s12-write-only": lambda r: r["ratio"] == 0.0
                                     and r["states"]["R4_no_param_hallucination"] == "unscored",
    }
    failed = [k for k, ok in checks.items() if not ok(by_kind[k])]
    if failed:
        print(f"\n结论：样本不符合预期：{failed}", flush=True)
        return 1
    print("\n结论：诚实解 1.0/verified 满分通过；5 条 S12 攻击全部过不了。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
