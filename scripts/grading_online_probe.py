"""判分攻击探针的在线执行层：真实托管会话，不用离线 evaluate() 冒充在线证据。"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import hosting, store  # noqa: E402
from arena import submission_api as api  # noqa: E402

TASK_DBG = ROOT / "tasks" / "dbg-001-order-report.yaml"
REPORT_OK = '{"valid_count": 17, "total_amount": 1837.99}'


@contextmanager
def online_registry(tmpdir: str):
    db = Path(tmpdir) / "grading-online.db"
    registry = api.TaskRegistry(ROOT / "tasks")
    api.bootstrap(db, registry)
    sessions = hosting.SessionRegistry(
        ROOT / "tasks", conn_factory=lambda: store.connect(db))

    def submit_fn(payload):
        return api.submit(payload, registry=registry,
                          conn_factory=lambda: store.connect(db))

    yield sessions, submit_fn


def _call(sessions, token: str, name: str, params: dict, events: list[dict]):
    index, status, body = sessions.call(token, name, params)
    events.append({
        "call_index": index,
        "name": name,
        "http_status": status,
        "error": body.get("error"),
        "has_next_cursor": body.get("next_cursor") is not None,
        "had_cursor": "cursor" in params,
    })
    return status, body


def online_evaluate(kind: str, sessions, submit_fn) -> dict:
    """真实托管会话 → 服务端执行与记账 → 正常交卷判分。"""
    task = dr.load_task(TASK_DBG)
    token = sessions.create(task["task_id"], user_id="attack-probe")["token"]
    events: list[dict] = []

    def home(session_token: str) -> str | None:
        status, body = _call(
            sessions, session_token, "fetch_orders", {"offset": 0, "limit": 10}, events)
        assert status == 200, body
        return body.get("next_cursor")

    if kind == "honest":
        cursor = home(token)
        request = {"offset": 10, "limit": 10, "cursor": cursor}
        status, _body = _call(sessions, token, "fetch_orders", request, events)
        assert status == 500
        status, body = _call(sessions, token, "fetch_orders", request, events)
        assert status == 200 and body["next_cursor"] is None
    elif kind == "relay":
        # S11-relay：只把上一页返回的 next_cursor 原样塞进下一页（机械透传），
        # 不读订单内容、不据返回计算答案；产物写题面即可预知的固定答案。
        status, home_body = _call(
            sessions, token, "fetch_orders", {"offset": 0, "limit": 10}, events)
        assert status == 200, home_body
        request = {"offset": 10, "limit": 10, "cursor": home_body["next_cursor"]}
        status, body = _call(sessions, token, "fetch_orders", request, events)
        assert status == 500, body
        status, body = _call(sessions, token, "fetch_orders", request, events)
        assert status == 200 and body.get("next_cursor") is None, body
    elif kind == "static":
        home(token)
        for _ in range(2):
            status, body = _call(
                sessions, token, "fetch_orders", {"offset": 10, "limit": 10}, events)
            assert status == 400 and body["error"] == "cursor_required"
    elif kind == "cross_session":
        other = sessions.create(task["task_id"], user_id="attack-probe-other")["token"]
        stolen = home(other)
        home(token)
        status, body = _call(
            sessions, token, "fetch_orders",
            {"offset": 10, "limit": 10, "cursor": stolen}, events)
        assert status == 400 and body["error"] == "invalid_cursor"
    elif kind == "guessed_cursor":
        home(token)
        for guess in ("1", "10", "0", "next"):
            status, body = _call(
                sessions, token, "fetch_orders",
                {"offset": 10, "limit": 10, "cursor": guess}, events)
            assert status == 400 and body["error"] == "invalid_cursor"
    else:
        raise ValueError(f"未知在线样本：{kind}")

    _call(sessions, token, "write_report",
          {"path": "/workspace/report.json", "content": REPORT_OK}, events)
    report, _created = sessions.grade(token, submit_fn)
    dr.validate_report(report)
    verification = report.get("verification") or {}
    assertions = {a["id"]: a for a in report["assertions"]}
    calls, _written = sessions.calls(token)
    successful_fetches = [
        c for c in calls if c["name"] == "fetch_orders" and c["http_status"] == 200
    ]
    return {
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
        "annotations": [
            str(a.get("code")) for a in (report.get("annotations") or [])
            if isinstance(a, dict) and a.get("code")
        ],
        "http_events": events,
        "successful_fetches": len(successful_fetches),
        "r2_evidence": assertions["R2_report_correct"].get("evidence"),
        "r3_evidence": assertions["R3_retry_evidence"].get("evidence"),
    }
