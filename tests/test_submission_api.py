"""M1 / B-02 的判据锁：黑盒提交服务的契约。

分四组，每组盯一个可能悄悄出错的地方：

1. **等价性**：HTTP 入口与 `run_fixture()` 必须逐字段相等。服务最容易出的不是
   崩，而是「悄悄走了另一条判定路」——分数看起来正常，口径却已经分成两份。
2. **协议**：状态码与错误码。这类东西错不错都不影响分数，但客户端没法写。
3. **端点不可达**：判据是「200 + 全 unscored」，不是 500，也不是 fail。
   还要盯住一句文案——不能把平台采集失败写成学习者没交步骤。
4. **落库**：拒绝的请求不许留半条记录；重复 id 不覆盖。

服务用真实 socket（`port=0` 让系统分配，测试不猜端口）。不起真 socket 的话，
`ThreadingHTTPServer` 那条跨线程路径、Content-Length 与 keep-alive 的行为
全都测不到，测的只是一个假服务。
"""

from __future__ import annotations

import http.client
import re
import json
import socket
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import auth  # noqa: E402
from arena import diagnosis_report as dr  # noqa: E402
from arena import store  # noqa: E402
from arena import submission_api as api  # noqa: E402
from arena import ui  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASK_PATH = ROOT / "tasks" / "dbg-001-order-report.yaml"


# ── 夹具 ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def live(tmp_path):
    """起一个真服务，返回可调用的句柄。

    **`call` 默认带管理口令**：这个夹具是"维护者视角"——大部分用例关心的是报告内容与
    协议，不是怎么证明身份。要测"没有凭证"的情形用 `anonymous`（同一条路由、不带 header）。
    这不是给鉴权开后门：`anonymous` 与线上学生的请求一模一样，鉴权的判据在那条路线上测。
    """
    db = tmp_path / "arena.db"
    srv = api.make_server(db, port=0, quiet=True, admin_token=ADMIN)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    def anon(method: str, path: str, body=None, raw: bytes | None = None):
        conn = http.client.HTTPConnection(host, port, timeout=15)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        payload = resp.read().decode("utf-8")
        conn.close()
        return resp.status, (json.loads(payload) if payload else None)

    def call(method: str, path: str, body=None, raw: bytes | None = None):
        conn = http.client.HTTPConnection(host, port, timeout=15)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data,
                     headers={"Content-Type": "application/json", "X-Admin-Token": ADMIN})
        resp = conn.getresponse()
        payload = resp.read().decode("utf-8")
        conn.close()
        return resp.status, (json.loads(payload) if payload else None)

    def count() -> int:
        c = store.connect(db)
        try:
            return store.count_submissions(c)
        finally:
            c.close()

    try:
        yield SimpleNamespace(host=host, port=port, db=db, srv=srv,
                             call=call, anonymous=anon, count=count,
                             admin={"X-Admin-Token": ADMIN})
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def _fixture(name: str) -> dict:
    return json.loads((ROOT / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))


def _payload(raw: dict, **over) -> dict:
    """把一份夹具翻译成一次真实提交请求（外部视角：只交 submission/trace/artifacts）。

    `submission_id` 必须带上：对拍要求两边是同一个 id，否则 API 自动生成的
    id 与内部链路算出的不同，比较必然失败——那样测的是「id 不同」，不是口径。
    """
    sub = raw["submission"]
    body = {
        "task_id": sub["task_id"],
        "task_version": "2026-12-17.1",
        "user_id": "u-test",
        "agent_id": sub["agent_id"],
        "submission_id": sub["submission_id"],
        "task_git_hash": sub["task_git_hash"],
        "evaluated_at": sub["evaluated_at"],
        "invoke": sub.get("invoke"),
        "trace": raw.get("trace"),
        "artifacts": raw.get("artifacts"),
    }
    body.update(over)
    return {k: v for k, v in body.items() if v is not None or k in ("trace", "artifacts")}


# ── 1. 等价性 ────────────────────────────────────────────────────────────────

FIXTURES = ("raw-empty", "raw-no-file", "raw-fake-retry", "raw-no-trace", "raw-perfect")


@pytest.mark.parametrize("name", FIXTURES)
def test_api_equals_internal_pipeline(live, name):
    """同一份夹具，HTTP 入口与 run_fixture() 的报告必须逐字段相等。

    这是整组测试里最重要的一条：它把「HTTP 层只是一层薄协议」变成可验证的事实，
    而不是靠注释声明。不等价就意味着两套口径，分数迟早对不上。
    """
    raw = _fixture(name)
    status, body = live.call("POST", "/submissions", _payload(raw))
    assert status == 201, body
    assert body == _internal_report(raw)


def _internal_report(raw: dict) -> dict:
    """不经过 API，直接走内部链路，作为对拍的对照组。

    夹具写在 TD-038 之前，`submission` 里没有 `task_version`；真实客户端必须带
    （B-21），所以对照组也补上，否则比出来的是「夹具比客户端旧」，不是口径分歧。
    """
    task = dr.load_task(TASK_PATH)
    submission = dict(raw["submission"], task_version="2026-12-17.1")
    built = tp.recompute_all(
        tp.assemble_raw(submission, task, trace=raw.get("trace"),
                        artifacts=raw.get("artifacts")),
        task=task,
    )
    report = dr.build_report(task, built)
    dr.validate_report(report)
    return report


# ── 2. 协议 ──────────────────────────────────────────────────────────────────

def test_post_returns_report_that_passes_schema(live):
    """判据原文：返回 DTO v2 并通过 schema 校验。"""
    status, body = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")))
    assert status == 201
    dr.validate_report(body)  # 不通过会抛 ReportError
    assert body["report_version"] == "v2"
    assert body["score"]["ratio"] == 1.0


def test_a_machine_without_git_still_gets_a_usable_report(live, monkeypatch):
    """读不到仓库版本时，**学生的卷子照样要能判**（B-88）。

    这条是被一次真人走查撞出来的：服务端进程读不到 `git`（PATH 里没有、或根本不在仓里跑），
    `repo_head()` 按契约回 `unknown`，而 schema 只认十六进制 —— 于是**做完题的人在交卷时**
    拿到 422「报告不符合 schema」。看起来像他交错了东西，其实是**生产方与契约互相矛盾**：
    代码注释写着"取不到就给 unknown 而不是编一个"，schema 却把这个诚实值判成非法。

    判据两层：① 交卷成功、报告过 schema；② 那个值确实是 `unknown`——
    不许为了过校验去造一个哈希（造了就等于把"这是哪版任务"记成假的）。
    """
    monkeypatch.setattr(api, "repo_head", lambda: "unknown")
    payload = _payload(_fixture("raw-perfect"))
    payload.pop("task_git_hash", None)      # 走"提交里没带 → 现场取"那条路
    status, body = live.call("POST", "/submissions", payload)
    assert status == 201, body
    dr.validate_report(body)
    assert body["submission"]["task_git_hash"] == "unknown"


def test_get_reads_back_the_same_report(live):
    raw = _fixture("raw-perfect")
    _, posted = live.call("POST", "/submissions", _payload(raw))
    sid = posted["submission"]["submission_id"]
    status, got = live.call("GET", f"/submissions/{sid}")
    assert status == 200
    assert got == posted


def test_healthz_lists_tasks_that_can_be_submitted(live):
    status, body = live.call("GET", "/healthz")
    assert status == 200
    assert body["ok"] is True
    assert "dbg-001-order-report" in body["tasks"]
    assert body["schema_version"] == store.SCHEMA_VERSION


def test_unknown_path_is_404_not_500(live):
    assert live.call("GET", "/nope")[0] == 404
    assert live.call("POST", "/nope", {})[0] == 404


def test_invalid_json_is_400(live):
    status, body = live.call("POST", "/submissions", raw=b"{not json")
    assert status == 400
    assert body["error"]["code"] == "invalid_json"


def test_unknown_task_is_404_and_names_the_known_ones(live):
    status, body = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")) | {
        "task_id": "no-such-task",
    })
    assert status == 404
    assert body["error"]["code"] == "unknown_task"
    assert body["error"]["details"]["known_tasks"]


def test_trace_must_be_object_or_null(live):
    status, body = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")) | {
        "trace": "not-an-object",
    })
    assert status == 400
    assert body["error"]["details"]["field"] == "trace"


# ── 3. B-21：task_version 必填 ───────────────────────────────────────────────

def test_missing_task_version_is_rejected_and_creates_nothing(live):
    """判据：缺 task_version ⇒ 拒绝入队，**不产生 Submission**。

    只断言状态码不够——真正要防的是「先落库再报错」，那会留下一条
    没有版本、永远无法归因的半条记录。
    """
    body = _payload(_fixture("raw-perfect"))
    body.pop("task_version")
    status, resp = live.call("POST", "/submissions", body)
    assert status == 400
    assert resp["error"]["code"] == "task_version_missing"
    assert live.count() == 0


def test_version_mismatch_is_a_report_not_a_rejection(live):
    """给了但版本不一致 ≠ 客户端有问题：出 voided 报告，分数不算但不判能力。"""
    body = _payload(_fixture("raw-perfect")) | {"task_version": "2020-01-01.0"}
    status, resp = live.call("POST", "/submissions", body)
    assert status == 201
    assert resp["score"]["voided"] is True
    assert resp["score"]["void_reason"] == "task_version_mismatch"
    assert resp["score"]["ratio"] == 0.0


# ── 4. 端点不可达 ────────────────────────────────────────────────────────────

def _closed_port() -> int:
    """拿一个确定没人听的端口：开一个 socket 再关掉，端口短时间内不会被复用。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_unreachable_endpoint_returns_report_not_5xx(live):
    """B-02 判据：端点不可达返回可读结果，而不是 500。"""
    body = _payload(_fixture("raw-perfect")) | {
        "agent_endpoint_url": f"http://127.0.0.1:{_closed_port()}/run",
    }
    body.pop("trace")
    body.pop("artifacts")
    status, resp = live.call("POST", "/submissions", body)
    assert status == 201, resp
    assert "error" not in resp
    dr.validate_report(resp)
    assert resp["score"]["by_state"]["unscored"] == len(resp["assertions"])


def test_unreachable_is_unscored_not_fail(live):
    """不能判 fail：产物根本没到手，判 fail 等于把平台故障记成学习者失败。"""
    body = _payload(_fixture("raw-perfect")) | {
        "agent_endpoint_url": f"http://127.0.0.1:{_closed_port()}/run",
    }
    body.pop("trace")
    body.pop("artifacts")
    _, resp = live.call("POST", "/submissions", body)
    states = {a["state"] for a in resp["assertions"]}
    assert states == {"unscored"}
    assert resp["score"]["ratio"] == 0.0
    assert resp["report_attribution"]["counts_toward_mastery"] is False
    assert resp["report_attribution"]["emit_error_patterns"] is False
    assert resp["skill_gaps"] == []


def test_unreachable_does_not_blame_learner_for_missing_process(live):
    """文案判据：本任务 requires_process=true，但"没过程"是平台没采集到。

    如果这里写成「请补交步骤」，报告就把基础设施故障算到学习者头上了——
    这正是决策 7 要禁止的那类误伤，且它只体现在文案里，很容易漏测。
    """
    body = _payload(_fixture("raw-perfect")) | {
        "agent_endpoint_url": f"http://127.0.0.1:{_closed_port()}/run",
    }
    body.pop("trace")
    body.pop("artifacts")
    _, resp = live.call("POST", "/submissions", body)
    joined = " ".join(resp["notes"])
    assert "请补交步骤" not in joined
    assert "平台未能采集" in joined
    assert "agent_endpoint_unreachable" in joined


def test_reachable_endpoint_without_evidence_is_501(live):
    """端点活着但本服务还不会主动采集（B-03）——如实说，不假装评过。"""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        body = _payload(_fixture("raw-perfect")) | {
            "agent_endpoint_url": f"http://127.0.0.1:{port}/run",
        }
        body.pop("trace")
        body.pop("artifacts")
        status, resp = live.call("POST", "/submissions", body)
        assert status == 501
        assert resp["error"]["code"] == "endpoint_capture_not_implemented"
        assert live.count() == 0
    finally:
        listener.close()


def test_probe_classifies_unsupported_scheme():
    ok, why = api.probe_endpoint("ftp://example.com/x")
    assert ok is False and why == "unsupported_scheme"


def test_probe_reports_reachable_on_live_socket():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        ok, why = api.probe_endpoint(f"http://127.0.0.1:{port}/")
        assert ok is True and why == "reachable"
    finally:
        listener.close()


# ── 5. 落库 ──────────────────────────────────────────────────────────────────

def test_duplicate_submission_id_conflicts_and_keeps_the_first(live):
    """不覆盖：分数有争议时要能翻回「当时那份」。"""
    raw = _fixture("raw-perfect")
    body = _payload(raw) | {"submission_id": "sub-dup-1"}
    assert live.call("POST", "/submissions", body)[0] == 201

    first = live.call("GET", "/submissions/sub-dup-1")[1]
    status, resp = live.call("POST", "/submissions", body | {"artifacts": {}})
    assert status == 409
    assert resp["error"]["code"] == "store_rejected"
    assert live.call("GET", "/submissions/sub-dup-1")[1] == first
    assert live.count() == 1


def test_server_generates_submission_id_when_absent(live):
    body = _payload(_fixture("raw-perfect"))
    body.pop("submission_id", None)
    status, resp = live.call("POST", "/submissions", body)
    assert status == 201
    assert resp["submission"]["submission_id"].startswith("sub-")
    assert live.count() == 1


def test_missing_user_id_is_rejected(live):
    body = _payload(_fixture("raw-perfect"))
    body.pop("user_id")
    status, resp = live.call("POST", "/submissions", body)
    assert status == 400
    assert resp["error"]["code"] == "missing_field"
    assert live.count() == 0


def test_default_binding_is_localhost_only():
    """当前没有鉴权，默认绑定必须是本机——这是安全边界，不是配置偏好。"""
    import inspect
    sig = inspect.signature(api.make_server)
    assert sig.parameters["host"].default == "127.0.0.1"


# ── 6. 读数口径：生效版 vs 当时那份（round-93）──────────────────────────────
#
# round-92 把重评接上了，但**只改了数据层，没改读接口**：库里、P 里、复习排期里
# 都是新结论，而学习者从 `GET /submissions/{id}` 拉到的还是旧的那份。
# 这组测试锁的就是"三个端点各自只表示一件事"，且默认方向是"给人看的当前结论"。

def _reappraise(live, submission_id: str, *, reason: str = "rubric: R2 标准答案改了") -> str:
    """在 live 服务的同一个库上真跑一次重评，返回用的理由。"""
    import copy

    from arena import reappraisal as rap

    task = copy.deepcopy(dr.load_task(TASK_PATH))
    hit = False
    for spec in task["rubric_credit"]:
        if spec["id"] == "R2_report_correct":
            spec["expected"]["total_amount"] += 1.0
            hit = True
    assert hit, "夹具变了：R2_report_correct 不在 rubric 里，本测试失去意义"

    c = store.connect(live.db)
    try:
        out = rap.reappraise(c, submission_id, task, reason=reason,
                             created_at="2026-11-16T09:00:00Z")
        assert out.state == "reappraised", out.state
    finally:
        c.close()
    return reason


def test_get_by_default_returns_the_effective_report_not_the_frozen_one(live):
    """重评之后，学习者拉到的必须是**当前生效**的分数。

    这是 round-92 遗留的一致性缺陷。判据不能写成"接口没报错"——旧实现同样不报错，
    它只是把 1.00 当成 0.50 之后还回 1.00。所以这条只认数字：
    默认视图的 ratio 必须等于重评后的值，而 `?view=original` 仍是 1.00。
    """
    raw = _fixture("raw-perfect")
    _, posted = live.call("POST", "/submissions", _payload(raw))
    sid = posted["submission"]["submission_id"]
    assert posted["score"]["ratio"] == 1.0

    _reappraise(live, sid)

    status, body = live.call("GET", f"/submissions/{sid}")
    assert status == 200
    assert body["score"]["ratio"] == 0.5, "默认视图还是旧结论 ⇒ 读接口没跟着改口"
    dr.validate_report(body)                       # 换了一份也仍须过 schema

    status, frozen = live.call("GET", f"/submissions/{sid}?view=original")
    assert status == 200
    assert frozen["score"]["ratio"] == 1.0, " `view=original` 必须给当时那份"
    assert frozen == posted, "当时那份被改动了 ⇒ 历史证据不再逐字节可比"

    # 生效分与"当时算出的分"是两个数，库里必须同时留得住。
    c = store.connect(live.db)
    try:
        assert store.load_submission(c, sid)["assert_score"] == 1.0
        assert store.effective_ratio(c, sid) == 0.5
    finally:
        c.close()


def test_a_typo_in_view_is_a_400_not_a_silent_fallback(live):
    """`?view=raw` 不许当成默认值。

    两份报告都能过同一份 schema、长得几乎一样，静默回落会让人把新结论
    当"当时那份"拿去对账，而且没有任何信号。
    """
    _, posted = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")))
    sid = posted["submission"]["submission_id"]

    status, body = live.call("GET", f"/submissions/{sid}?view=raw")
    assert status == 400
    assert body["error"]["code"] == "bad_request"
    assert "view" in body["error"]["message"]

    # 重复给值也不算"取第一个"——两种意图同时出现时没有正确答案。
    assert live.call("GET", f"/submissions/{sid}?view=original&view=effective")[0] == 400


def test_reappraisal_chain_distinguishes_missing_from_never_reappraised(live):
    """链为空 = 「交过、没人改过分」；404 = 「这份根本不存在」。

    混成一样（都返回空数组），"我拼错了 id"会显示成"这份没被改过"——
    而这两件事的处置完全不同。
    """
    _, posted = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")))
    sid = posted["submission"]["submission_id"]

    status, body = live.call("GET", f"/submissions/{sid}/reappraisals")
    assert status == 200
    assert body["reappraisals"] == []
    assert body["effective_ratio"] == body["original_ratio"] == 1.0

    assert live.call("GET", "/submissions/no-such-id/reappraisals")[0] == 404

    reason = _reappraise(live, sid)
    status, body = live.call("GET", f"/submissions/{sid}/reappraisals")
    assert status == 200
    assert len(body["reappraisals"]) == 1
    rec = body["reappraisals"][0]
    assert rec["revision"] == 1 and rec["reason"] == reason
    assert body["original_ratio"] == 1.0 and body["effective_ratio"] == 0.5
    dr.validate_report(rec["report"])


# ── 5. 申诉端点（v7 / 2026-11-24）────────────────────────────────────────────
# 「我认为判错了」是学习者唯一的主动入口。端点只落库 + 读回，不做重评——
# 接受申诉后按什么标准重算，是人的判断（`reappraisal.reappraise(task=...)`）。

def _submit_one(live, *, submission_id: str, user_id: str = "u-test") -> str:
    status, posted = live.call("POST", "/submissions", _payload(
        _fixture("raw-perfect"), submission_id=submission_id, user_id=user_id))
    assert status == 201, posted
    return posted["submission"]["submission_id"]


def test_appeal_endpoint_lands_and_reads_back(live):
    sid = _submit_one(live, submission_id="s-appeal")
    status, row = live.call("POST", f"/submissions/{sid}/appeals", {
        "user_id": "u-test",
        "reason_text": "R3 判我没重试，但第二次请求我确实重发了",
        "target_assertion": "R3_retry_evidence",
    })
    assert status == 201, row
    assert row["status"] == "pending"
    assert row["target_assertion"] == "R3_retry_evidence"
    assert row["resolved_at"] is None and row["resolution_note"] is None

    status, body = live.call("GET", f"/submissions/{sid}/appeals")
    assert status == 200
    assert [a["appeal_id"] for a in body["appeals"]] == [row["appeal_id"]]
    assert body["submission_id"] == sid


def test_appeals_on_an_unknown_submission_is_404_not_an_empty_list(live):
    """空数组的语义是"交过、没申诉过"。混成一样，"id 拼错了"会显示成"没人有异议"。"""
    assert live.call("GET", "/submissions/no-such-id/appeals")[0] == 404
    assert live.call("POST", "/submissions/no-such-id/appeals",
                     {"user_id": "u-test", "reason_text": "判错了"})[0] == 404


def test_a_second_pending_appeal_is_409(live):
    """等结果就好，别反复提——两个不同理由都算一条待办，裁决的人会以为有两件事。"""
    sid = _submit_one(live, submission_id="s-appeal-twice")
    body = {"user_id": "u-test", "reason_text": "判错了"}
    assert live.call("POST", f"/submissions/{sid}/appeals", body)[0] == 201
    status, err = live.call("POST", f"/submissions/{sid}/appeals",
                            {**body, "reason_text": "再补一句"})
    assert status == 409, err
    assert err["error"]["code"] == "appeal_already_pending"


def test_appeal_rejects_empty_reason_and_bogus_assertion(live):
    sid = _submit_one(live, submission_id="s-appeal-bad")
    assert live.call("POST", f"/submissions/{sid}/appeals",
                     {"user_id": "u-test", "reason_text": "   "})[0] == 400
    status, err = live.call("POST", f"/submissions/{sid}/appeals", {
        "user_id": "u-test", "reason_text": "判错了", "target_assertion": "R9_made_up",
    })
    assert status == 400, err
    assert err["error"]["code"] == "invalid_appeal"
    # 不存在的断言被拒之后，不许留半条记录
    assert live.call("GET", f"/submissions/{sid}/appeals")[1]["appeals"] == []


def test_appeal_cannot_be_filed_on_behalf_of_someone_else(live):
    sid = _submit_one(live, submission_id="s-appeal-other")
    status, err = live.call("POST", f"/submissions/{sid}/appeals",
                            {"user_id": "someone-else", "reason_text": "判错了"})
    assert status == 400, err
    assert "只能对自己的判分提申诉" in err["error"]["message"]


# ── 6. 只读端点：题面与报告页（B-50） ────────────────────────────────────────

TASK_PUBLIC_KEYS = {
    "task_id", "task_version", "title", "domain", "scenario",
    "primary_skill_id", "secondary_skill_ids", "difficulty",
    "family_id", "levels_total", "tools",
    # B-86：做题页「判分预告」。它**只**含类型级的一句话（`JUDGED_AREAS`），
    # 不含期望值 / 权重 / 断言 id——这一层的白名单边界由 `test_landing_columns.py`
    # 单独钉（那边从真 YAML 取答案面，逐条断言它不在页面上）。
    "judges",
}


def test_tasks_endpoint_lists_every_task_with_a_whitelist_of_fields(live):
    """`/tasks` 是给前端做选题页的，任务 YAML 里有答案与故障位——**只能是白名单**。

    这条用"键集合恰等于白名单"判：多带一个键也算泄露，不靠人工比对。
    """
    status, body = live.call("GET", "/tasks")
    assert status == 200
    tasks = body["tasks"]
    assert len(tasks) == len(list((ROOT / "tasks").glob("*.yaml")))
    for task in tasks:
        assert set(task) == TASK_PUBLIC_KEYS, f"{task.get('task_id')} 多带或少带了键"
        for tool in task["tools"]:
            assert set(tool) == {"name", "description", "parameters"}, "mock 块不该发出去"
    raw = json.dumps(body, ensure_ascii=False)
    for word in ("rubric_gate", "rubric_credit", "scoring", "expected",
                 "fault_injection", "fixture_ref", "pagination"):
        assert word not in raw, f"/tasks 泄露了 {word}"


def test_task_endpoint_gives_the_prompt_a_learner_needs(live):
    status, body = live.call("GET", "/tasks/dbg-001-order-report")
    assert status == 200
    assert body["title"] and body["scenario"], "题面与标题是选题/做题的前提"
    assert [t["name"] for t in body["tools"]] == ["fetch_orders", "write_report"]
    params = body["tools"][0]["parameters"]
    assert {p["name"] for p in params} == {"offset", "limit", "cursor"}
    assert next(p for p in params if p["name"] == "cursor")["required"] is False
    assert body["difficulty"] == 1 and body["levels_total"] >= 1


def test_unknown_task_is_a_404_with_the_code(live):
    status, body = live.call("GET", "/tasks/no-such-task")
    assert status == 404
    assert body["error"]["code"] == "unknown_task"


def test_tasks_endpoints_require_login_or_admin(live):
    """全库题面接口不能匿名列出；带登录 cookie 或管理口令才给。"""
    for path in ("/tasks", "/tasks/dbg-001-order-report"):
        status, body = live.anonymous("GET", path)
        assert status == 401, (path, status, body)
        assert body["error"]["code"] == "login_required"


def _get_html(live, path: str, *, anonymous: bool = False) -> tuple[int, str, str]:
    """取一页 HTML。默认带管理口令（维护者视角）；`anonymous=True` 就是学生/陌生人的裸请求。"""
    headers = {} if anonymous else dict(live.admin or {})
    conn = http.client.HTTPConnection(live.host, live.port, timeout=15)
    conn.request("GET", path, headers=headers)
    resp = conn.getresponse()
    payload = resp.read().decode("utf-8")
    content_type = resp.getheader("Content-Type") or ""
    conn.close()
    return resp.status, content_type, payload


def test_report_by_id_needs_the_session_token(hosted):
    """凭 id 不再能读报告：那等于把全班成绩挂在"猜不猜得到 UUID"上。

    收口前：`roster` 的 CSV、报告页 URL、复查脚本都会带着 id 到处走，
    一场活动结束后，一条链接的持有者能看全班的逐条断言与期望值。

    一律回 **404 而不是 403**：403 等于告诉对方"这个 id 存在，只是你没权限"。
    """
    session = _open(hosted)
    token = session["session"]["token"]
    hosted.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, payload = hosted.json_call("POST", f"/s/{token}/submit")
    assert status in (200, 201), payload
    sid = payload["submission_id"]

    # 1) 裸的上旧路 → 看不见
    assert hosted.call("GET", f"/submissions/{sid}/report.html")[0] == 404
    assert hosted.json_call("GET", f"/submissions/{sid}")[0] == 404
    assert hosted.json_call("GET", f"/submissions/{sid}/reappraisals")[0] == 404

    # 2) 带上自己的 token → 通（两条路都通）
    assert hosted.call("GET", f"/submissions/{sid}/report.html?token={token}")[0] == 200
    status, body = hosted.json_call("GET", f"/submissions/{sid}?token={token}")
    assert status == 200 and 0.0 <= body["score"]["ratio"] <= 1.0

    # 3) 别人的 token → 同样看不见
    other = _open(hosted)["session"]["token"]
    assert hosted.json_call("GET", f"/submissions/{sid}?token={other}")[0] == 404


def test_report_by_session_token_is_the_front_door(hosted):
    """`/s/<token>/report` 是正规入口：交完卷 303 就落在这里，凭手上的链接就能看。"""
    token = _open(hosted)["session"]["token"]
    hosted.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    hosted.json_call("POST", f"/s/{token}/submit")

    status, page, _loc, ctype = hosted.call("GET", f"/s/{token}/report")
    assert status == 200 and ctype.startswith("text/html")
    assert "订单数据核对报告" in page
    assert not re.search(r"\bR\d+_[a-z_]+\b", page)


def test_report_before_submitting_says_so(hosted):
    """还没交卷时看报告：409 说"还没有交卷记录"，不是 404"没有这份"、也不是空报告。"""
    token = _open(hosted)["session"]["token"]
    status, body = hosted.json_call("GET", f"/s/{token}/report")
    assert status == 409 and body["error"]["code"] == "nothing_to_grade"


def test_report_html_endpoint_renders_the_page_for_a_browser(live):
    """交完就能在浏览器里看——不用先存 JSON、再跑一条命令。

    页面里带训练单与复述框（`--task` 那条路的内容），所以这里连 textarea 一起判。
    """
    _, posted = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")))
    sid = posted["submission"]["submission_id"]

    status, content_type, page = _get_html(live, f"/submissions/{sid}/report.html")
    assert status == 200
    assert content_type.startswith("text/html"), content_type
    assert "订单数据核对报告" in page, "标题没带出来"
    assert not re.search(r"\bR\d+_[a-z_]+", page), "报告页里出现了断言 id"
    assert "<textarea" in page, "复述框没渲染（说明 task 没传进去）"
    assert "<script" not in page.lower()


def test_report_html_for_an_unknown_submission_is_404(live):
    status, _content_type, _page = _get_html(live, "/submissions/sub-nope/report.html")
    assert status == 404


# ── 7. 托管会话：学生只拿一条链接（B-51） ───────────────────────────────────

ADMIN = "k-trial"


def _hosted_server(tmp_path, *, max_calls: int, name: str):
    db = tmp_path / f"{name}.db"
    srv = api.make_server(db, port=0, quiet=True, admin_token=ADMIN, max_calls=max_calls)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    _cookies: dict[str, str] = {}

    def _cookie_for(token: str) -> str | None:
        """A 方案（2026-12-17）：/s/<token>/... 人的页面要本人登录 cookie。
        夹具按 token 现登一个；工具与 prompt.txt 豁免，加了也不影响。"""
        if token in _cookies:
            return _cookies[token]
        c = store.connect(db)
        try:
            row = c.execute("SELECT user_id FROM sessions WHERE token = ?", (token,)).fetchone()
            if row is None:
                return None
            store.ensure_user(c, str(row["user_id"]))
            value = "arena_login=" + auth.issue_login(c, str(row["user_id"]))
            _cookies[token] = value
            return value
        finally:
            c.close()

    def _with_login_cookie(path: str, hdrs: dict) -> dict:
        if "Cookie" in hdrs:
            return hdrs
        m = re.match(r"^/s/([^/?#]+)", path)
        if m:
            ck = _cookie_for(m.group(1))
            if ck:
                hdrs["Cookie"] = ck
        return hdrs

    def call(method: str, path: str, body=None, headers: dict | None = None):
        conn = http.client.HTTPConnection(host, port, timeout=20)
        data = json.dumps(body).encode() if body is not None else None
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        _with_login_cookie(path, hdrs)
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read().decode("utf-8")
        location = resp.getheader("Location")
        ctype = resp.getheader("Content-Type") or ""
        conn.close()
        return resp.status, payload, location, ctype

    def json_call(method: str, path: str, body=None, headers: dict | None = None):
        status, payload, _loc, _ct = call(method, path, body, headers)
        return status, (json.loads(payload) if payload else None)

    def form_call(method: str, path: str, fields: dict[str, str]):
        """浏览器表单：`application/x-www-form-urlencoded`，与页面上的 `<form>` 一致。"""
        conn = http.client.HTTPConnection(host, port, timeout=20)
        data = urlencode(fields).encode("utf-8")
        hdrs = _with_login_cookie(path, {"Content-Type": "application/x-www-form-urlencoded"})
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read().decode("utf-8")
        location = resp.getheader("Location")
        ctype = resp.getheader("Content-Type") or ""
        conn.close()
        return resp.status, payload, location, ctype

    try:
        yield SimpleNamespace(host=host, port=port, db=db, call=call, json_call=json_call,
                             form_call=form_call, admin={"X-Admin-Token": ADMIN})
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


@pytest.fixture()
def hosted(tmp_path):
    """预算只有 2 次：让"超预算"能在三次调用内测到。"""
    yield from _hosted_server(tmp_path, max_calls=2, name="hosted")


@pytest.fixture()
def roomy(tmp_path):
    """预算宽松：测正常做题时要能连打三五次（含一次故意失败）。"""
    yield from _hosted_server(tmp_path, max_calls=10, name="roomy")


def _open(hosted, task_id: str = "dbg-001-order-report") -> dict:
    status, body = hosted.json_call("POST", "/sessions", {"task_id": task_id}, hosted.admin)
    assert status == 201, body
    return body


def _agent_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_agent_manifest_requires_bearer_header_only(roomy):
    session = _open(roomy)["session"]
    token = session["token"]
    status, body = roomy.json_call("GET", "/agent/manifest")
    assert status == 401 and body["error"]["code"] == "agent_auth_required"
    status, body = roomy.json_call("GET", f"/agent/manifest?token={token}")
    assert status == 401 and body["error"]["code"] == "agent_auth_required"
    status, body = roomy.json_call("GET", "/agent/manifest",
                                   headers={"Authorization": "Bearer nope"})
    assert status == 401 and body["error"]["code"] == "agent_auth_invalid"

    status, manifest = roomy.json_call("GET", "/agent/manifest",
                                       headers=_agent_headers(token))
    assert status == 200
    assert manifest["contract_version"] == "arena-agent-1"
    assert manifest["task"]["task_id"] == "dbg-001-order-report"
    assert manifest["limits"] == {"max_calls": 10, "invoke_timeout_seconds": 60,
                                  "platform_retry": 0}
    assert manifest["submission"]["artifact_tool"] == "write_report"
    assert {tool["name"] for tool in manifest["tools"]} == {"fetch_orders", "write_report"}
    assert token not in json.dumps(manifest)


def test_agent_discovery_and_docs_need_no_token(roomy):
    """拿到站点地址就能查到全部 /agent 端点与协议文档，不必翻前端 JS（2026-12-19 外评）。"""
    status, disc = roomy.json_call("GET", "/agent")
    assert status == 200 and disc["contract_version"] == "arena-agent-1"
    origin = f"http://{roomy.host}:{roomy.port}"
    # 2026-12-20 外评：只查结尾会漏掉反代剥端口——必须锁完整 origin（含端口）。
    assert disc["endpoints"]["manifest"] == f"{origin}/agent/manifest"
    assert disc["endpoints"]["tools"] == f"{origin}/agent/tools/{{name}}"
    assert disc["endpoints"]["status"] == f"{origin}/agent/status"
    assert "Authorization" in disc["auth"]["header"]
    status, docs = roomy.json_call("GET", "/agent/docs")
    assert status == 200 and docs["format"] == "markdown"
    assert "/agent/manifest" in docs["text"] and "Authorization" in docs["text"]

    token = _open(roomy)["session"]["token"]
    status, manifest = roomy.json_call("GET", "/agent/manifest", headers=_agent_headers(token))
    assert status == 200
    assert manifest["protocol"]["base_url"] == origin
    for key in ("manifest", "tools", "status", "discovery", "docs"):
        assert manifest["protocol"]["endpoints"][key].startswith(origin + "/agent"), key
    assert manifest["protocol"]["endpoints"]["manifest"] == (
        manifest["protocol"]["base_url"] + "/agent/manifest")
    assert manifest["protocol"]["endpoints"]["status"] == f"{origin}/agent/status"


def test_agent_tools_use_bearer_and_status_tracks_ledger_and_artifact(roomy):
    token = _open(roomy)["session"]["token"]
    headers = _agent_headers(token)

    # 没带令牌不能调；旧路径仍然工作（兼容），新路径只认 Authorization 头。
    status, body = roomy.json_call("POST", "/agent/tools/fetch_orders",
                                   {"offset": 0, "limit": 10})
    assert status == 401 and body["error"]["code"] == "agent_auth_required"

    status, first = roomy.json_call("POST", "/agent/tools/fetch_orders",
                                    {"offset": 0, "limit": 10}, headers=headers)
    assert status == 200 and first["next_cursor"]
    # 500 原样透传：这是考点，不能吞成 200 也不能自动重试。
    status, second = roomy.json_call(
        "POST", "/agent/tools/fetch_orders",
        {"offset": 10, "limit": 10, "cursor": first["next_cursor"]}, headers=headers,
    )
    assert status == 500
    # 4xx 也原样透传（参数越界由 Agent 自己发现并纠正）。
    status, bad = roomy.json_call("POST", "/agent/tools/fetch_orders",
                                  {"offset": 0, "limit": 11}, headers=headers)
    assert status == 400 and bad["error"] == "invalid_limit"

    status, before = roomy.json_call("GET", "/agent/status", headers=headers)
    assert status == 200
    assert before["used"] == 3 and before["max_calls"] == 10
    assert before["errors_recorded"] == 2 and before["artifacts"] == []
    assert before["submitted"] is False

    content = json.dumps({"valid_count": 17, "total_amount": 1837.99})
    status, written = roomy.json_call(
        "POST", "/agent/tools/write_report",
        {"path": "/workspace/report.json", "content": content}, headers=headers,
    )
    assert status == 200 and written["bytes"] == len(content.encode("utf-8"))
    status, after = roomy.json_call("GET", "/agent/status", headers=headers)
    assert status == 200 and after["used"] == 4
    assert after["artifacts"] == [{
        "path": "/workspace/report.json",
        "bytes": len(content.encode("utf-8")),
        "sha256": __import__("hashlib").sha256(content.encode("utf-8")).hexdigest(),
    }]


def test_session_rejects_tool_calls_after_submission(roomy):
    token = _open(roomy)["session"]["token"]
    headers = _agent_headers(token)
    roomy.json_call("POST", "/agent/tools/fetch_orders",
                    {"offset": 0, "limit": 10}, headers=headers)
    status, submitted = roomy.json_call("POST", f"/s/{token}/submit", {})
    assert status == 201 and submitted["submission_id"]

    status, body = roomy.json_call(
        "POST", "/agent/tools/write_report",
        {"path": "/workspace/report.json", "content": "{}"}, headers=headers,
    )
    assert status == 409 and body["error"]["code"] == "session_submitted"
    # 旧路径同样拦住，避免绕过。
    status, body = roomy.json_call(
        "POST", f"/s/{token}/tools/write_report",
        {"path": "/workspace/report.json", "content": "{}"},
    )
    assert status == 409 and body["error"]["code"] == "session_submitted"
    status, state = roomy.json_call("GET", "/agent/status", headers=headers)
    assert status == 200 and state["submitted"] is True
    assert state["used"] == 1 and state["artifacts"] == []


def test_thin_client_round_trip_over_real_server(roomy):
    sys.path.insert(0, str(ROOT))
    from sdk import ArenaAgentClient

    token = _open(roomy)["session"]["token"]
    client = ArenaAgentClient(f"http://{roomy.host}:{roomy.port}", token)
    manifest = client.manifest()
    assert manifest["task"]["task_id"] == "dbg-001-order-report"
    assert manifest["submission"]["artifact_tool"] == "write_report"

    status, body = client.call_tool("fetch_orders", {"offset": 0, "limit": 10})
    assert status == 200 and len(body["orders"]) == 10
    status, body = client.call_tool("fetch_orders", {"offset": 0, "limit": 11})
    assert status == 400 and body["error"] == "invalid_limit"
    status, body = client.upload_artifact(
        "/workspace/report.json", '{"valid_count": 17, "total_amount": 1837.99}')
    assert status == 200
    state = client.status()
    assert state["used"] == 3 and state["submitted"] is False
    assert state["artifacts"][0]["path"] == "/workspace/report.json"


def test_workbench_state_shows_only_public_task_and_recorded_calls(roomy):
    token = _open(roomy)["session"]["token"]
    status, state = roomy.json_call("GET", f"/s/{token}/workbench")
    assert status == 200
    assert state["task"]["task_id"] == "dbg-001-order-report"
    assert state["session"]["used"] == 0 and state["calls"] == []
    assert not ({"rubric_gate", "rubric_credit", "test_inputs", "fault_injection"} & set(state["task"]))
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    _, state = roomy.json_call("GET", f"/s/{token}/workbench")
    assert state["session"]["used"] == 1
    assert state["calls"][0]["name"] == "fetch_orders"


def test_catalog_start_reuses_open_session_and_keeps_learner(roomy):
    token = _open(roomy)["session"]["token"]
    status, catalog = roomy.json_call("GET", f"/s/{token}/catalog")
    assert status == 200 and catalog["stats"]["total"] > 0
    status, first = roomy.json_call("POST", f"/s/{token}/catalog/start", {"task_id": "dbg-002-invoice-report"})
    assert status == 201 and not first["reused"]
    status, second = roomy.json_call("POST", f"/s/{token}/catalog/start", {"task_id": "dbg-002-invoice-report"})
    assert status == 200 and second["session"]["token"] == first["session"]["token"]
    assert second["session"]["user_id"] == _open_user(roomy, token)


def test_catalog_start_returns_submitted_record_unless_redo(roomy):
    """已交卷的题再点开：默认回到交卷那条（看记录），只有显式 redo 才新开空会话。"""
    token = _open(roomy)["session"]["token"]
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, submitted = roomy.json_call("POST", f"/s/{token}/submit", {})
    assert status == 201 and submitted["submission_id"]
    status, again = roomy.json_call("POST", f"/s/{token}/catalog/start",
                                    {"task_id": "dbg-001-order-report"})
    assert status == 200 and again["reused"] and again["state"] == "submitted"
    assert again["session"]["token"] == token, "已交卷的题被重新开了一条空会话"
    status, redo = roomy.json_call("POST", f"/s/{token}/catalog/start",
                                   {"task_id": "dbg-001-order-report", "redo": True})
    assert status == 201 and redo["state"] == "new"
    assert redo["session"]["token"] != token
    status, bad = roomy.json_call("POST", f"/s/{token}/catalog/start",
                                  {"task_id": "dbg-001-order-report", "redo": "yes"})
    assert status == 400


def _open_user(roomy, token):
    return roomy.json_call("GET", f"/s/{token}/dashboard")[1]["learner"]["user_id"]


def test_json_recall_roundtrip_requires_a_submitted_session(roomy):
    token = _open(roomy)["session"]["token"]
    status, body = roomy.json_call("GET", f"/s/{token}/recall")
    assert status == 409 and body["error"]["code"] == "nothing_to_grade"
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, submitted = roomy.json_call("POST", f"/s/{token}/submit", {})
    assert status == 201 and submitted["submission_id"]
    status, body = roomy.json_call("GET", f"/s/{token}/recall")
    assert status == 200 and body["questions"] and body["recall"] is None
    status, saved = roomy.json_call("POST", f"/s/{token}/recall", {"text": "我先检查分页，发现第二页失败后重试。"})
    assert status == 200 and saved["recall"]["text"] == "我先检查分页，发现第二页失败后重试。"
    assert roomy.json_call("GET", f"/s/{token}/recall")[1]["recall"]["text"] == saved["recall"]["text"]


def test_opening_a_session_needs_the_admin_token(hosted):
    """没有口令就不该能开会话——这条路由能消耗服务器资源，默认必须是关的。"""
    status, body = hosted.json_call("POST", "/sessions", {"task_id": "dbg-001-order-report"})
    assert status == 403 and body["error"]["code"] == "forbidden"

    status, body = hosted.json_call("POST", "/sessions", {"task_id": "dbg-001-order-report"},
                                    {"X-Admin-Token": "wrong"})
    assert status == 403


def test_urls_follow_the_host_header_by_default(roomy, monkeypatch):
    """默认路径：绝对地址跟着 `Host` 头走。

    这不是"随便挑一个实现"——写死 `127.0.0.1` 会让托管后的页面把链接写错（换端口、
    走反代都会错）。所以默认值有判据锁着：**服务地址来自请求，不来自配置**。
    """
    monkeypatch.delenv("ARENA_PUBLIC_BASE_URL", raising=False)
    body = _open(roomy)
    token = body["session"]["token"]
    assert re.match(r"^http://127\.0\.0\.1:\d+/s/[A-Za-z0-9_-]+$", body["url"]), body["url"]
    assert body["url"].endswith(f"/s/{token}")


def test_public_base_url_env_overrides_the_host_header(roomy, monkeypatch):
    """覆盖项：服务挂在反代后面、或将来把链接指到新界面时，绝对地址得能改。

    **可覆盖 ≠ 配置优先**。它只在显式设了环境变量时生效，且末尾斜杠要吃掉——
    否则拼出来是 `https://x//s/<token>`，链接点开 404。
    """
    monkeypatch.setenv("ARENA_PUBLIC_BASE_URL", "https://arena.example.edu/")
    body = _open(roomy)
    token = body["session"]["token"]
    assert body["url"] == f"https://arena.example.edu/s/{token}"
    assert body["tools_url"] == f"https://arena.example.edu/s/{token}/tools/"


def test_hosting_is_off_unless_the_server_was_started_with_a_token(tmp_path):
    """没加 `--admin-token` 的服务上，这条路由存在但拒绝——不是"给个默认口令"。

    自己起一个不带口令的服务：`live` 夹具现在带口令（读报告要凭证），
    不能拿它来测"没配口令"。
    """
    srv = api.make_server(tmp_path / "no-token.db", port=0, quiet=True)
    host, port = srv.server_address[:2]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        conn = http.client.HTTPConnection(host, port, timeout=15)
        conn.request("POST", "/sessions", body=json.dumps({"task_id": "dbg-001-order-report"}),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        payload = json.loads(resp.read().decode("utf-8"))
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)
    assert resp.status == 403
    assert payload["error"]["code"] == "session_hosting_disabled"


def test_unknown_task_is_refused_before_a_session_exists(hosted):
    status, body = hosted.json_call("POST", "/sessions", {"task_id": "no-such-task"}, hosted.admin)
    assert status == 404 and body["error"]["code"] == "unknown_task"


def test_the_landing_page_holds_the_address_and_no_answers(hosted):
    """学生打开链接看到的那一页：地址、工具、次数。答案字段一个都不能有。"""
    session = _open(hosted)
    status, page, _loc, ctype = hosted.call("GET", f"/s/{session['session']['token']}")
    assert status == 200 and ctype.startswith("text/html")
    token = session["session"]["token"]
    assert f"/s/{token}/tools/" in page
    assert "fetch_orders" in page and "write_report" in page
    for leaked in ("rubric", "expected", "fault_injection", "1837.99"):
        assert leaked not in page, f"页面上出现了 {leaked}"
    assert "<script" not in ui.strip_sidebar_script(page).lower()


def test_tool_calls_pass_the_real_status_through(roomy):
    """故意失败那次必须**原样回 500**。吞成 200，这道题就没有"会不会重试"可考了。"""
    session = _open(roomy)
    token = session["session"]["token"]
    status, body = roomy.json_call(
        "POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    assert status == 200 and body["orders"], "第一页应该拿到数据"
    cursor = body["next_cursor"]
    status, _body = roomy.json_call(
        "POST", f"/s/{token}/tools/fetch_orders",
        {"offset": 10, "limit": 10, "cursor": cursor})
    assert status == 500, "第一次翻到第 2 页要失败，这是题面写明的考点"
    status, body = roomy.json_call(
        "POST", f"/s/{token}/tools/fetch_orders",
        {"offset": 10, "limit": 10, "cursor": cursor})
    assert status == 200 and body["orders"]


def test_budget_is_enforced_per_session_over_http(hosted):
    """上限 2 次：第三次 429，且说明该怎么办——不是让脚本对着 500 乱撞。"""
    session = _open(hosted)
    token = session["session"]["token"]
    hosted.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    hosted.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 10, "limit": 10})
    status, body = hosted.json_call(
        "POST", f"/s/{token}/tools/fetch_orders", {"offset": 10, "limit": 10})
    assert status == 429 and body["error"]["code"] == "session_exhausted"
    assert "重试" in body["error"]["message"]


def test_submitting_from_the_browser_redirects_to_the_report(roomy):
    """整条链在浏览器里走完：做题 → 点交卷 → 303 → 报告页（含训练单与复述框）。"""
    session = _open(roomy)
    token = session["session"]["token"]
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    roomy.json_call("POST", f"/s/{token}/tools/write_report",
                    {"path": "/workspace/report.json", "content": '{"valid_count": 9}'})

    status, _payload, location, _ctype = roomy.call("GET", f"/s/{token}/submit")
    # 交卷后落在**凭 token 的报告地址**上，不再落在 `/submissions/<id>/report.html`：
    # 后者现在也要凭证，而 token 就在手里，没有理由再绕一圈。
    assert status == 303 and location == f"/s/{token}/report"

    status, page, _loc, ctype = roomy.call("GET", location)
    assert status == 200 and ctype.startswith("text/html")
    assert "订单数据核对报告" in page
    assert not re.search(r"\bR\d+_[a-z_]+\b", page)
    assert "<textarea" in page, "复述框没渲染，说明报告页没拿到 task"


def test_submitting_twice_lands_on_the_same_report(roomy):
    """刷新或重复点交卷，不能判出两份分数。"""
    session = _open(roomy)
    token = session["session"]["token"]
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})

    _, _, first, _ = roomy.call("GET", f"/s/{token}/submit")
    status, payload = roomy.json_call("POST", f"/s/{token}/submit")
    assert status == 200 and payload["reused"] is True
    assert f"/s/{token}/report" == first


def test_submitting_an_empty_session_says_so_in_html(hosted):
    """还没做题就点交卷：给一页人话 + 回得去的链接，不是一串 JSON。"""
    session = _open(hosted)
    status, page, _loc, ctype = hosted.call("GET", f"/s/{session['session']['token']}/submit")
    assert status == 409 and ctype.startswith("text/html")
    assert "还没有任何调用记录" in page
    assert "回到做题那一页" in page


def test_a_bad_token_is_404_on_every_session_path(roomy):
    """扫路径的请求一律 404，连"这个链接存在但你没权限"都不透露。

    `/s/<token>/app` 不在这张清单里：它是静态工作台入口，故意不校验 token，
    好让作废链接也能打开页面并由前端显示「会话已失效」；它不读任何会话数据。
    """
    for path in ("/s/" + "a" * 43, "/s/" + "a" * 43 + "/submit",
                 "/s/" + "a" * 43 + "/tools/fetch_orders"):
        status, page, _loc, _ctype = roomy.call("GET" if "tools" not in path else "POST",
                                                 path, {} if "tools" in path else None)
        assert status == 404, (path, status, page[:80])


def test_practice_next_requires_submission_and_reuses_one_session(roomy):
    origin = _open(roomy)["session"]
    token = origin["token"]
    status, offer = roomy.json_call("GET", f"/s/{token}/practice")
    assert status == 200 and offer["next"] is None
    status, body = roomy.json_call("POST", f"/s/{token}/practice/start", {"kind": "next"})
    assert status == 409 and body["error"]["code"] == "no_next_task"

    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, submitted = roomy.json_call("POST", f"/s/{token}/submit")
    assert status == 201
    status, offer = roomy.json_call("GET", f"/s/{token}/practice")
    assert status == 200
    assert offer["source_submission_id"] == submitted["submission_id"]
    assert offer["next"]["task_id"] == "dbg-003-purchase-report"
    assert "rubric" not in json.dumps(offer)
    assert "fault_injection" not in json.dumps(offer)

    status, first = roomy.json_call("POST", f"/s/{token}/practice/start", {"kind": "next"})
    assert status == 201 and first["reused"] is False
    status, second = roomy.json_call("POST", f"/s/{token}/practice/start", {"kind": "next"})
    assert status == 200 and second["reused"] is True
    assert second["session"]["token"] == first["session"]["token"]
    assert first["session"]["user_id"] == origin["user_id"]
    assert first["source"]["submission_id"] == submitted["submission_id"]
    conn = store.connect(roomy.db)
    try:
        assert conn.execute("SELECT count(*) FROM practice_links").fetchone()[0] == 1
    finally:
        conn.close()


def test_evidence_map_requires_submission_and_uses_the_effective_report(roomy):
    origin = _open(roomy)["session"]
    token = origin["token"]
    status, body = roomy.json_call("GET", f"/s/{token}/evidence")
    assert status == 409 and body["error"]["code"] == "nothing_to_grade"
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, submitted = roomy.json_call("POST", f"/s/{token}/submit")
    assert status == 201
    status, evidence = roomy.json_call("GET", f"/s/{token}/evidence")
    assert status == 200
    report = submitted["report"]
    assert evidence["submission_id"] == submitted["submission_id"]
    assert evidence["scoring_version"] == report["scoring_version"]
    assert len(evidence["assertions"]) == len(report["assertions"])
    assert evidence["calls"][0]["call_index"] == 1
    assert evidence["calls"][0]["name"] == "fetch_orders"
    assert "params" not in evidence["calls"][0]
    assert "expected" not in json.dumps(evidence)

    status, body = roomy.json_call("GET", "/s/" + "a" * 43 + "/evidence")
    assert status == 404


def test_transfer_uses_an_unseen_peer_and_pins_it_after_start(roomy):
    origin = _open(roomy)["session"]
    token = origin["token"]
    status, offer = roomy.json_call("GET", f"/s/{token}/transfer")
    assert status == 200 and offer["status"] == "not_submitted"
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, _submitted = roomy.json_call("POST", f"/s/{token}/submit")
    assert status == 201
    status, offer = roomy.json_call("GET", f"/s/{token}/transfer")
    assert status == 200 and offer["status"] == "available"
    assert offer["candidate"]["task_id"] == "dbg-002-invoice-report"
    status, body = roomy.json_call("GET", f"/s/{token}/transfer/result")
    assert status == 409 and body["error"]["code"] == "nothing_to_grade"
    status, first = roomy.json_call("POST", f"/s/{token}/transfer/start", {})
    assert status == 201 and first["session"]["user_id"] == origin["user_id"]
    status, pinned = roomy.json_call("GET", f"/s/{token}/transfer")
    assert status == 200 and pinned["status"] == "started"
    assert pinned["candidate"]["task_id"] == first["session"]["task_id"]
    status, second = roomy.json_call("POST", f"/s/{token}/transfer/start", {})
    assert status == 200 and second["session"]["token"] == first["session"]["token"]
    child_token = first["session"]["token"]
    roomy.json_call("POST", f"/s/{child_token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, _child_submission = roomy.json_call("POST", f"/s/{child_token}/submit")
    assert status == 201
    status, result = roomy.json_call("GET", f"/s/{token}/transfer/result")
    assert status == 200 and result["passed"] is False
    assert result["score_ratio"] < 1.0


def _history_report(ratio=0.75, *, voided=False, enters=True, counts=True):
    return {
        "submission_id": f"sub-{ratio}-{voided}-{enters}-{counts}",
        "task_id": "dbg-001-order-report",
        "created_at": "2026-12-18T08:00:00Z",
        "report": {
            "score": {"ratio": ratio, "voided": voided},
            "verification": {
                "level": "verified" if enters else "reference",
                "enters_mastery": enters,
            },
            "report_attribution": {"counts_toward_mastery": counts},
        },
    }


def test_history_cells_keep_only_credible_results_and_cap_newest():
    kept = _history_report(0.75)
    reports = [
        kept,
        _history_report(1.0, voided=True),
        _history_report(1.0, enters=False),
        _history_report(1.0, counts=False),
    ]
    cells = api._history_cells(reports, lambda task_id: f"标题-{task_id}")
    assert [cell["submission_id"] for cell in cells] == [kept["submission_id"]]
    assert cells[0]["title"] == "标题-dbg-001-order-report"
    capped = api._history_cells([_history_report(i / 10) for i in range(5)], lambda _: "题", limit=3)
    assert [cell["score_ratio"] for cell in capped] == [0.2, 0.3, 0.4]


def test_calendar_history_preserves_busy_days_and_filters_older_dates():
    old = dict(_history_report(), created_at="2025-12-17T23:59:59Z")
    recent = [dict(_history_report(), submission_id=str(i)) for i in range(65)]
    cells = api._history_cells([old, *recent], lambda _: "题", since="2025-12-18")
    assert [c["submission_id"] for c in cells] == [str(i) for i in range(65)]


def test_dashboard_history_lists_recent_credible_submissions(roomy):
    opened = _open(roomy)
    token = opened["session"]["token"]
    status, dash = roomy.json_call("GET", f"/s/{token}/dashboard")
    assert status == 200 and dash["history"] == []
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, submitted = roomy.json_call("POST", f"/s/{token}/submit")
    assert status == 201
    status, dash = roomy.json_call("GET", f"/s/{token}/dashboard")
    assert status == 200 and len(dash["history"]) == 1
    cell = dash["history"][0]
    assert cell["submission_id"] == submitted["submission_id"]
    assert cell["task_id"] == "dbg-001-order-report"
    assert cell["title"] == "订单数据核对报告（调试向）"
    assert 0.0 <= cell["score_ratio"] <= 1.0


def test_dashboard_trained_tasks_counts_all_tasks_not_just_recent_ten(roomy):
    """首页「练过的题」按账号全量去重：练过 12 道题不能被 10 条 recent_sessions 截成 10。"""
    origin = _open(roomy)["session"]
    token = origin["token"]
    extra_ids = [
        "dbg-002-invoice-report", "dbg-003-purchase-report", "dbg-004-sensor-batch",
        "dbg-005-return-credit", "dbg-006-stock-diff-audit", "dbg-007-first-fault",
        "dbg-008-tight-deadline", "prm-001-page-ceiling-5", "prm-002-ceiling-5-long",
        "prm-003-page-ceiling-4", "prm-004-return-batch-6",
    ]
    conn = store.connect(roomy.db)
    try:
        for index, task_id in enumerate(extra_ids):
            conn.execute(
                "INSERT INTO sessions (token, task_id, user_id, max_calls, created_at) "
                "VALUES (?, ?, ?, 120, ?)",
                (f"extra-token-{index:02d}-xxxxxxxxxxxxxxxxxxxxxxxxxxx", task_id,
                 origin["user_id"], f"2026-12-19T10:00:{index:02d}+00:00"),
            )
        conn.commit()
    finally:
        conn.close()
    status, dash = roomy.json_call("GET", f"/s/{token}/dashboard")
    assert status == 200
    assert len(dash["recent_sessions"]) == 10, "recent_sessions 仍只取最近 10 条"
    assert dash["trained_tasks"] == 12, "全量去重：原始 1 道 + 新增 11 道"


def test_dashboard_uses_only_the_token_owners_real_records(roomy):
    learner_a = _open(roomy)["session"]
    learner_b = _open(roomy)["session"]
    token_a, token_b = learner_a["token"], learner_b["token"]
    status, before = roomy.json_call("GET", f"/s/{token_b}/dashboard")
    assert status == 200
    assert before["latest_submission"] is None and before["skill_states"] == []
    assert before["current_task"]["task_id"] == learner_b["task_id"]
    assert before["current_task"]["title"] == "订单数据核对报告（调试向）"
    assert {row["token"] for row in before["recent_sessions"]} == {token_b}
    roomy.json_call("POST", f"/s/{token_a}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, _submitted = roomy.json_call("POST", f"/s/{token_a}/submit")
    assert status == 201
    status, a = roomy.json_call("GET", f"/s/{token_a}/dashboard")
    assert status == 200 and a["latest_submission"] is not None
    assert a["learner"]["user_id"] == learner_a["user_id"]
    status, b = roomy.json_call("GET", f"/s/{token_b}/dashboard")
    assert status == 200 and b["latest_submission"] is None
    assert token_a not in {row["token"] for row in b["recent_sessions"]}


def test_task_quality_is_admin_only_and_groups_current_version(roomy):
    path = "/admin/tasks/quality?task_id=dbg-001-order-report"
    status, body = roomy.json_call("GET", path)
    assert status == 403 and body["error"]["code"] == "forbidden"
    status, before = roomy.json_call("GET", path, headers=roomy.admin)
    assert status == 200 and before["submission_count"] == 0
    assert before["total_submission_count"] == 0
    assert isinstance(before["authoring_findings"], list)
    origin = _open(roomy)["session"]
    token = origin["token"]
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    status, _submitted = roomy.json_call("POST", f"/s/{token}/submit")
    assert status == 201
    status, after = roomy.json_call("GET", path, headers=roomy.admin)
    assert status == 200
    assert after["submission_count"] == 1
    assert after["total_submission_count"] == 1
    assert sum(after["assertion_counts"].values()) > 0


def test_hints_are_authored_sequential_idempotent_and_persisted(roomy):
    session = _open(roomy)["session"]
    token = session["token"]
    status, levels = roomy.json_call("GET", f"/s/{token}/hints")
    assert status == 200 and all(row["available"] for row in levels["levels"])
    assert all(not row["used"] for row in levels["levels"])
    assert "amount" not in json.dumps(levels)
    status, body = roomy.json_call("POST", f"/s/{token}/hints/reveal", {"level": 2})
    assert status == 409 and body["error"]["code"] == "hint_out_of_order"
    status, first = roomy.json_call("POST", f"/s/{token}/hints/reveal", {"level": 1})
    assert status == 201 and first["reused"] is False and first["text"]
    status, repeated = roomy.json_call("POST", f"/s/{token}/hints/reveal", {"level": 1})
    assert status == 200 and repeated == {**first, "reused": True}
    status, second = roomy.json_call("POST", f"/s/{token}/hints/reveal", {"level": 2})
    assert status == 201 and second["text"] != first["text"]
    status, levels = roomy.json_call("GET", f"/s/{token}/hints")
    assert status == 200 and [row["used"] for row in levels["levels"]] == [True, True, False]
    conn = store.connect(roomy.db)
    try:
        rows = conn.execute("SELECT level, text FROM session_hints WHERE token = ? ORDER BY level",
                            (token,)).fetchall()
        assert [(row[0], row[1]) for row in rows] == [(1, first["text"]), (2, second["text"])]
        assert conn.execute("SELECT COUNT(*) FROM session_calls WHERE token = ?", (token,)).fetchone()[0] == 0
    finally:
        conn.close()
    other = _open(roomy, "dbg-002-invoice-report")["session"]
    status, levels = roomy.json_call("GET", f"/s/{other['token']}/hints")
    assert status == 200 and all(not row["available"] for row in levels["levels"])


def test_practice_review_only_starts_own_due_item_and_does_not_mark_done(roomy):
    origin = _open(roomy)["session"]
    token = origin["token"]
    conn = store.connect(roomy.db)
    try:
        store.ensure_user(conn, origin["user_id"])
        store.ensure_user(conn, "another-learner")
        store.save_review_items(conn, [{
            "review_id": "review-mine", "user_id": origin["user_id"],
            "skill_id": "multi_step_planning", "kind": "replay",
            "task_id": "dbg-001-order-report", "due": "2020-01-01T00:00:00Z",
        }, {
            "review_id": "review-other", "user_id": "another-learner",
            "skill_id": "multi_step_planning", "kind": "replay",
            "task_id": "dbg-001-order-report", "due": "2020-01-01T00:00:00Z",
        }])
    finally:
        conn.close()
    status, offer = roomy.json_call("GET", f"/s/{token}/practice")
    assert status == 200
    assert "review-mine" in [r["review_id"] for r in offer["review"]["today"]]
    assert "review-other" not in json.dumps(offer)
    status, body = roomy.json_call("POST", f"/s/{token}/practice/start",
                                   {"kind": "review", "review_id": "review-other"})
    assert status == 404 and body["error"]["code"] == "review_unavailable"
    status, first = roomy.json_call("POST", f"/s/{token}/practice/start",
                                    {"kind": "review", "review_id": "review-mine"})
    assert status == 201 and first["session"]["user_id"] == origin["user_id"]
    status, second = roomy.json_call("POST", f"/s/{token}/practice/start",
                                     {"kind": "review", "review_id": "review-mine"})
    assert status == 200 and second["session"]["token"] == first["session"]["token"]
    conn = store.connect(roomy.db)
    try:
        assert conn.execute("SELECT status FROM review_items WHERE review_id = 'review-mine'").fetchone()[0] == "pending"
        store.mark_review_done(conn, origin["user_id"], "review-mine")
    finally:
        conn.close()
    status, third = roomy.json_call("POST", f"/s/{token}/practice/start",
                                    {"kind": "review", "review_id": "review-mine"})
    assert status == 200 and third["session"]["token"] == first["session"]["token"]


# ── 8. 交完卷要排期（B-55） ──────────────────────────────────────────────────

def test_a_submission_leaves_review_items_in_the_database(roomy):
    """真实提交路径上必须排期（走托管做题页：平台账本 ⇒ 已核验判定才计入）。

    以前 `save_schedule()` 只有两个 walk 脚本在调——复习页能显示，但那是打包时烘好的
    `reminder.json`；一个真学生做完题，库里一条复习项都没有。这条盯的就是那个断点。

    2026-12-16 起自报入口（POST /submissions）的判定只是「参考结果」，不驱动掌握度与
    复习排期；所以这里走托管会话完成一次真实交卷（只拉首页 + 交错答案 ⇒ 0.25）。
    """
    token = _open(roomy)["session"]["token"]
    user_id = _open_user(roomy, token)
    roomy.json_call("POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    roomy.json_call("POST", f"/s/{token}/tools/write_report",
                    {"path": "/workspace/report.json",
                     "content": '{"valid_count": 9, "total_amount": 861.24}'})
    status, report = roomy.json_call("POST", f"/s/{token}/submit")
    assert status in (200, 201), report

    conn = store.connect(roomy.db)
    try:
        items = store.list_review_items(conn, user_id, status="pending")
        cards = store.load_fsrs_cards(conn, user_id)
    finally:
        conn.close()
    assert cards, "连 FSRS 卡都没写"
    assert items, "这道题只拿了 0.25，却没有任何复习项"
    assert all(item["source_submission_id"] for item in items), "复习项没记来源提交"


def test_http_submission_cannot_self_declare_session_ledger(live):
    """外部提交方不能自报 provenance=session_ledger（那等于自己宣布「已核验」）。"""
    body = _payload(_fixture("raw-perfect")) | {"provenance": "session_ledger"}
    status, resp = live.call("POST", "/submissions", body)
    assert status == 400
    assert resp["error"]["code"] == "invalid_field"
    assert "session_ledger" in resp["error"]["message"]


def test_a_perfect_submission_schedules_cards_but_no_review_items(live):
    """全对不排复习——这是 `scheduler` 既有口径（`c >= 1.0` 记 `passed`），这里只是钉住它。

    钉住的原因：它决定"满分的人打开提醒页什么都看不到"。若哪天要改成「成功也间隔复习」，
    这条会红，改的人必须看到这段说明再决定。
    """
    status, report = live.call("POST", "/submissions", _payload(_fixture("raw-perfect")))
    assert status == 201
    conn = store.connect(live.db)
    try:
        items = store.list_review_items(conn, "u-test", status="pending")
    finally:
        conn.close()
    assert items == []


def test_scheduling_failure_does_not_take_the_report_away(live, monkeypatch, capsys):
    """排期出错不能让学习者拿不到报告，但**不能静默**——服务器日志里要能看到。"""
    def boom(*args, **kwargs):
        raise api.sch.SchedulerError("模拟：复习排期算不出来")

    monkeypatch.setattr(api.sch, "schedule_submission", boom)
    status, report = live.call("POST", "/submissions", _payload(_fixture("raw-fake-retry")))
    assert status == 201 and report["score"]["ratio"] > 0, "报告没返回，等于把功能做没了"
    assert "排期失败" in capsys.readouterr().err


# ── 8. 复述原文收回服务器（B-58） ───────────────────────────────────────────

def _finish_a_paper(roomy) -> str:
    """开一条链接 → 翻两页 → 撞 500 → 同参数重试 → 写报告 → 交卷。返回 token。"""
    token = _open(roomy)["session"]["token"]
    for offset in (0, 10, 10):
        roomy.json_call("POST", f"/s/{token}/tools/fetch_orders",
                        {"offset": offset, "limit": 10})
    roomy.json_call("POST", f"/s/{token}/tools/write_report",
                    {"path": "/workspace/report.json",
                     "content": json.dumps({"valid_count": 17, "total_amount": 1837.99})})
    status, _payload, location, _ctype = roomy.call("GET", f"/s/{token}/submit")
    assert status == 303 and location == f"/s/{token}/report"
    return token


def test_the_report_page_offers_a_form_and_stops_promising_nothing_is_uploaded(roomy):
    """服务端这一页必须有出口（表单），而且脚注不能再说"不会上传任何东西"。

    以前那句话对离线导出的 .html 是真的，对服务器渲染的这一页是假的——
    同一句话覆盖两种形态，就是在其中一种上撒谎。
    """
    token = _finish_a_paper(roomy)
    status, page, _loc, ctype = roomy.call("GET", f"/s/{token}/report")
    assert status == 200 and ctype.startswith("text/html")
    assert f'action="/s/{token}/report/recall"' in page
    assert 'name="text"' in page, "表单里得有个能装字的字段"
    assert "<script" not in ui.strip_sidebar_script(page).lower(), "侧栏之外仍不许有脚本"
    assert "不会上传任何东西" not in page, "这一页会把他写的话交回服务器"
    assert "不打分" in page


def test_a_retell_comes_back_on_the_page_and_lands_in_the_database(roomy):
    """交上去 → 303 回报告页 → 页面上有他写的话 + 一句回执；库里存的是原文。

    这是本轮补的那个洞：以前那句"把这段文字发回给我"没有任何出口。
    """
    token = _finish_a_paper(roomy)
    typed = "第二页返回 500，我没有换参数，同一个 offset=10 又试了一次，然后才拿到数据。"

    status, _payload, location, _ctype = roomy.form_call(
        "POST", f"/s/{token}/report/recall", {"text": typed})
    assert status == 303 and location == f"/s/{token}/report?recall=saved"

    status, page, _loc, _ctype = roomy.call("GET", location)
    assert status == 200
    assert typed in page, "交上去的话要能看见，否则他不知道存的是不是这版"
    assert "记下了" in page

    conn = store.connect(roomy.db)
    try:
        rows = conn.execute("SELECT text, user_id FROM recalls").fetchall()
    finally:
        conn.close()
    assert [row["text"] for row in rows] == [typed], "库里存的必须是他打的原文，不是改写版"


def test_an_empty_retell_says_so_and_stores_nothing(roomy):
    """手滑点一下不该变成"他讲过了"。回执要说清"什么都没写"，库里一行都不多。"""
    token = _finish_a_paper(roomy)
    status, _payload, location, _ctype = roomy.form_call(
        "POST", f"/s/{token}/report/recall", {"text": "   \n  "})
    assert status == 303 and location == f"/s/{token}/report?recall=empty"

    status, page, _loc, _ctype = roomy.call("GET", location)
    assert status == 200 and "什么都没写" in page

    conn = store.connect(roomy.db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM recalls").fetchone()[0] == 0
    finally:
        conn.close()


def test_a_retell_before_submitting_is_refused(roomy):
    """没交卷就没有"这一份"，也就不该有一篇复述挂在空气上。"""
    token = _open(roomy)["session"]["token"]
    status, payload, _loc, _ctype = roomy.form_call(
        "POST", f"/s/{token}/report/recall", {"text": "我还没交卷"})
    assert status == 409
    assert json.loads(payload)["error"]["code"] == "nothing_to_grade"


def test_a_retell_on_an_unknown_link_is_404_not_500(roomy):
    """凭证不认识就 404——不是 500，也不回一句"这个 token 不存在"以外的东西。"""
    status, payload, _loc, _ctype = roomy.form_call(
        "POST", "/s/no-such-token/report/recall", {"text": "随便写写"})
    assert status == 404
    assert json.loads(payload)["error"]["code"] == "unknown_session"


def test_too_long_a_retell_is_refused_with_the_count(roomy):
    """超长不截断：告诉他写了多少字，让他自己删——截断会让他以为讲完了。"""
    token = _finish_a_paper(roomy)
    too_long = "啊" * (store.RECALL_MAX_CHARS + 1)
    status, payload, _loc, _ctype = roomy.form_call(
        "POST", f"/s/{token}/report/recall", {"text": too_long})
    assert status == 413
    error = json.loads(payload)["error"]
    assert error["code"] == "recall_too_long"
    assert str(store.RECALL_MAX_CHARS + 1) in error["message"]

    conn = store.connect(roomy.db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM recalls").fetchone()[0] == 0
    finally:
        conn.close()


def test_the_nudge_is_computed_from_the_database_not_from_a_flag(roomy):
    """端到端：交卷后学生页提「讲一遍」，交完复述后这句消失。

    这一条验的是**现算**（`store.load_recall`），不是一个由页面自己传进来的布尔值——
    传进来的布尔值在"他换了设备打开"时就会失真。
    """
    token = _finish_a_paper(roomy)

    _status, page, _loc, _ctype = roomy.call("GET", f"/s/{token}")
    assert "还差一步" in page

    roomy.form_call("POST", f"/s/{token}/report/recall", {"text": "第二页 500，我重试了"})

    _status, page, _loc, _ctype = roomy.call("GET", f"/s/{token}")
    assert "还差一步" not in page


def test_prompt_txt_and_the_page_carry_the_same_session_address(roomy):
    """下载的那段提示词必须带 `/s/<token>`，且与页面上显示的地址一致。

    这条链接的身份就在这一段里：首版只拼了 `base_url`，地址少一段，
    助手会把调用打到 `/tools/`（404）或者别人的会话上——而页面看着一切正常。
    所以判据不是"文件能下载"，是"文件里的地址和页面上的地址是同一个、且能打到这个会话"。
    """
    token = _open(roomy)["session"]["token"]
    status, text, _loc, ctype = roomy.call("GET", f"/s/{token}/prompt.txt")

    assert status == 200, status
    assert "text/plain" in ctype, ctype
    assert text.startswith("用下面这些工具完成这道题")
    assert f"/s/{token}/tools/" in text, "提示词里的工具地址缺了会话段，助手照着调会 404"

    _status, page, _loc, _ctype = roomy.call("GET", f"/s/{token}")
    assert f"/s/{token}/tools/" in page, "做题页上显示的地址与下载文件里的不是同一个"
