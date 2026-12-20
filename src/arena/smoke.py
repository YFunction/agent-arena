"""上线自检：一条链路从"开链接"走到"看见报告"（B-85）。

## 为什么要有它

单元测试把每一层都钉住了，但没有一条用例走**真 socket** 的完整路：
`test_hosting` 直接调 `SessionRegistry`（不起 HTTP），`test_submission_api` 起服务但只打
单条路由。于是「路由接错一个前缀」「303 的 Location 少了 token」「报告页在服务端那一版
带了脚本」这类错，两边都拦不住——它们都发生在**层与层之间**。

上线前人要回答的问题只有一个：**把这台机器打开，一个人从头做到尾，会不会看见报告。**
这个文件就是那个问题的可执行版本。

## 两个用法，对应两个不同的问题

- `python scripts/smoke_e2e.py`（自己起一个临时服务）：**这条链路本身有没有坏**。
  CI、改完之后跑，几秒钟出结论。
- `python scripts/smoke_e2e.py --base-url http://<host>:<port> --admin-token <口令>`：
  **这台机器上的服务是不是好的**。这才是"第一次上线自检"真正要跑的那一次——
  自己起临时服务证明的是代码，不是那台机器（端口、反向代理、数据库路径都可能不一样）。

## 为什么故意做一份错答案

一次全过的报告只用到"通过"那一半页面。「期望 vs 实际」「证据折叠」这些块只在**有证据的
失败**上出现，而它们正是报告页存在的理由。所以自检里第二份提交是**故意做错**的：
只拉一页、总额写错。看到"有缺陷"是对的，不是自检失败。

## 不判分对不对，只看"看见没有"

自检断言的是**结构性事实**（状态码、页面里有哪几块、页面里没有脚本和外链），
不重复评测器的判分逻辑。理由同报告页的证据筛选（B-83）：在这里重算一遍分数，
就是给自己造第二个真相源，两边一旦漂移，自检会替判分器背书。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
from dataclasses import dataclass
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import ui

TASK = "dbg-001-order-report"
ADMIN = "smoke-admin-token"
DEFAULT_TASK = TASK
MAX_BODY = 4 * 1024 * 1024


@dataclass(frozen=True)
class Step:
    """走过的一步。`detail` 是通过之后仍然值得说一句的事实（次数、分数、块名）。"""

    title: str
    detail: str = ""


class SmokeFailed(RuntimeError):
    """某一步没走通。带上**已经走通的那些步**，否则失败时看不到进度到哪。"""

    def __init__(self, message: str, steps: list[Step]):
        super().__init__(message)
        self.steps = steps


class _Client:
    """每个请求一条连接：服务端是 `ThreadingHTTPServer`，不给它猜 keep-alive。"""

    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        # 自检用管理口令走"人的页面"（A 方案起这些页面要登录；维护者口令可免 cookie）
        self.admin_token: str | None = None

    def request(self, method: str, path: str, body: Any = None,
                headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
        payload = None
        head = dict(headers or {})
        if self.admin_token and "X-Admin-Token" not in head:
            head["X-Admin-Token"] = self.admin_token
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            head.setdefault("Content-Type", "application/json")
            head["Content-Length"] = str(len(payload))
        conn = HTTPConnection(self.host, self.port, timeout=30)
        try:
            conn.request(method, path, body=payload, headers=head)
            resp = conn.getresponse()
            raw = resp.read(MAX_BODY)
            text = raw.decode("utf-8", "replace")
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, text
        finally:
            conn.close()

    def json(self, method: str, path: str, body: Any = None,
             headers: dict[str, str] | None = None) -> tuple[int, dict, str]:
        status, head, text = self.request(method, path, body, headers)
        try:
            parsed = json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            raise AssertionError(f"{method} {path} 应回 JSON，实际前 120 字：{text[:120]!r}")
        return status, parsed, text


def _why_status(what: str, want: int | tuple[int, ...], got: int, body: str) -> str:
    want_text = want if isinstance(want, tuple) else (want,)
    return (f"{what} 期望状态码 {'/'.join(str(w) for w in want_text)}，实际 {got}；"
            f"响应：{body[:200].strip() or '（空）'}")


def _expect_status(what: str, want: int | tuple[int, ...], status: int, body: str) -> None:
    if isinstance(want, tuple):
        ok = status in want
    else:
        ok = status == want
    if not ok:
        raise AssertionError(_why_status(what, want, status, body))


def _require_full_origin(what: str, url: Any, host: str, port: int) -> None:
    """绝对地址必须与本次访问的 origin 完全一致——含端口（2026-12-20 外评）。

    原来只断言路径结尾是 `/agent/manifest`；反代 `Host $host` 剥掉 `:8091` 后，
    服务端发出的绝对地址少了端口，单测和旧冒烟全绿，外部 Agent 却会连错地址。
    """
    if not isinstance(url, str) or not url:
        raise AssertionError(f"{what} 没给出绝对地址：{url!r}")
    parts = urlsplit(url)
    default_port = 443 if parts.scheme == "https" else 80
    actual_port = parts.port or default_port
    if parts.scheme not in ("http", "https") or parts.hostname != host or actual_port != port:
        raise AssertionError(
            f"{what}={url!r} 的 origin 与本次访问的 http://{host}:{port} 不一致"
            "——反向代理可能剥掉了端口，或地址覆盖项写成了错的 origin"
        )


def _script_free(what: str, html: str) -> None:
    """红线：**除了侧栏那一段，不许有别的脚本**；也不许外链资源；单文件。

    B-91 起侧栏可以收起（还带 Ctrl+B），那需要一段内联脚本——零脚本做不到快捷键。
    收窄的做法是把它钉成常量：先把 `ui.SIDEBAR_SCRIPT` 从页面里摘掉，再查 `<script`。
    这样"多写一段脚本"照样红，而侧栏那一段是**白名单里的唯一一段**。

    离线导出的报告没有这段（`render_html` 不给 nav），所以导出版仍然严格零脚本。

    **查的是"取资源"的写法，不是"出现网址"**：做题页上那段话里就有它自己的绝对地址
    （`http://<host>/s/<token>/tools/`，要贴给助手的那一行），那是给人用的文字，
    不是页面去拉的东西。按 `http://` 一刀切会把正常页面判成外链——
    判据要盯住真正的那件事。
    """
    low = html.replace(ui.SIDEBAR_SCRIPT, "").lower()
    for bad, why in (
        ("<script", "页面里有侧栏之外的脚本"),
        ("<link ", "页面外挂了样式表/字体"),
        ("@import", "CSS 里引了外部样式"),
        ("url(http", "样式里引了网络资源"),
        (" src=", "页面引了外部资源（img/iframe/script 都算）"),
    ):
        if bad in low:
            raise AssertionError(f"{what} 破了红线：{why}（命中 {bad!r}）")


def run(host: str, port: int, admin_token: str = ADMIN,
        task_id: str = DEFAULT_TASK) -> list[Step]:
    """对着一个**已经在跑**的服务走完整条路。返回走通的每一步；走不通就抛 `SmokeFailed`。"""
    steps: list[Step] = []
    try:
        client = _Client(host, port)
        client.admin_token = admin_token
        _walk(client, admin_token, task_id, steps)
    except AssertionError as exc:
        # 断言散在各个小工具里（状态码、红线），它们不该各自知道"已经走了几步"。
        # 在这里一次性带上进度：失败时最要紧的是**走到哪了**，不是这行断言怎么写的。
        raise SmokeFailed(str(exc), steps) from None
    return steps


def _walk(client: _Client, admin_token: str, task_id: str, steps: list[Step]) -> None:
    def ok(title: str, detail: str = "") -> None:
        steps.append(Step(title, detail))

    def fail(title: str, why: str) -> None:
        raise SmokeFailed(f"{title}：{why}", steps)

    # ── 1. 服务活着，题在册 ────────────────────────────────────────────────
    title = "服务探活 /healthz"
    try:
        status, head, body = client.request("GET", "/healthz")
    except OSError as exc:
        fail(title, f"连不上 {client.host}:{client.port}（{exc}）"
                    "——服务没起来，或者端口/反向代理不对")
    _expect_status(title, 200, status, body)
    health = json.loads(body)
    if not health.get("ok"):
        fail(title, f"ok 不是 true：{health}")
    if task_id not in (health.get("tasks") or []):
        fail(title, f"题不在册：{task_id}（这台服务的任务目录里没有它）")
    ok(title, f"{len(health['tasks'])} 道题在册，schema v{health.get('schema_version')}")

    # ── 2. 没口令开不了新会话 ─────────────────────────────────────────────
    title = "没口令开不了会话"
    status, _payload, body = client.json("POST", "/sessions", {"task_id": task_id},
                                         headers={"X-Admin-Token": "wrong-token"})
    _expect_status(title, 403, status, body)
    ok(title, "口令错 → 403（不是默认放行）")

    # ── 3. 开一条链接 ────────────────────────────────────────────────────
    title = "开一条做题链接"
    status, payload, body = client.json("POST", "/sessions", {"task_id": task_id},
                                        headers={"X-Admin-Token": admin_token})
    if status == 403:
        fail(title, "管理口令不对——服务启动时的 --admin-token 与这次给的不一样")
    _expect_status(title, 201, status, body)
    token = str((payload.get("session") or {}).get("token") or "")
    if len(token) < 20:
        fail(title, f"拿到的会话编号太短：{token!r}")
    ok(title, f"token {token[:6]}…（{len(token)} 位）")

    # ── 3b. 绝对地址 origin 必须完整带端口（2026-12-20 外评）───────────────
    title = "绝对地址带完整 origin（含端口）"
    host, port = client.host, client.port
    _require_full_origin("开链接返回的 url", (payload or {}).get("url"), host, port)
    _require_full_origin("开链接返回的 tools_url", (payload or {}).get("tools_url"), host, port)
    status, manifest, body = client.json(
        "GET", "/agent/manifest",
        headers={"Authorization": f"Bearer {token}"})
    _expect_status(title, 200, status, body)
    protocol = (manifest or {}).get("protocol") or {}
    base = protocol.get("base_url")
    _require_full_origin("manifest.protocol.base_url", base, host, port)
    endpoints = protocol.get("endpoints") or {}
    for key in ("manifest", "tools", "status", "discovery", "docs"):
        _require_full_origin(f"manifest.protocol.endpoints.{key}", endpoints.get(key), host, port)
    if endpoints.get("manifest") != f"{str(base).rstrip('/')}/agent/manifest":
        fail(title, f"manifest 地址与 endpoints.manifest 不一致：{base!r} / {endpoints.get('manifest')!r}")
    status, started, body = client.json(
        "POST", f"/s/{token}/catalog/start", {"task_id": task_id})
    _expect_status(title, (200, 201), status, body)
    _require_full_origin("catalog/start 返回的 url", (started or {}).get("url"), host, port)
    ok(title, f"url / tools_url / manifest / catalog 都以 http://{host}:{port} 开头")

    # ── 4. 做题页：给了地址和工具，没夹带答案 ─────────────────────────────
    title = "做题页给出地址与工具清单"
    status, _head, page = client.request("GET", f"/s/{token}")
    _expect_status(title, 200, status, page)
    _script_free(title, page)
    for need in (f"/s/{token}/tools/", "fetch_orders", "write_report"):
        if need not in page:
            fail(title, f"页面上找不到 {need!r}——学习者拿不到可贴给助手的地址")
    for leak in ("rubric", "expected", "1837.99", "fault_injection"):
        if leak in page:
            fail(title, f"做题页泄露了 {leak!r}（白名单题面被绕过）")
    ok(title, "地址 + 两个工具 + 侧栏之外无脚本，且没有期望值与故障配置")

    # ── 5. 没交卷就看报告：说清楚，不装成 404 ────────────────────────────
    title = "没交卷时看报告给 409"
    status, payload, body = client.json("GET", f"/s/{token}/report")
    _expect_status(title, 409, status, body)
    ok(title, str((payload or {}).get("error", {}).get("code") or "409"))

    # ── 6–8. 三次工具调用：正常页 / 故障页 / 重试同一页 ─────────────────
    title = "调工具：第一页 200"
    status, payload, body = client.json(
        "POST", f"/s/{token}/tools/fetch_orders", {"offset": 0, "limit": 10})
    _expect_status(title, 200, status, body)
    rows = len((payload or {}).get("orders") or [])
    if rows != 10:
        fail(title, f"第一页应有 10 条，实际 {rows} 条")
    ok(title, f"{rows} 条，total={(payload or {}).get('total')}")
    cursor = (payload or {}).get("next_cursor")
    if not cursor:
        fail(title, "第一页没有返回 next_cursor，无法按链式契约翻页")

    title = "踩到故障：500 原样回放"
    status, _payload, body = client.json(
        "POST", f"/s/{token}/tools/fetch_orders",
        {"offset": 10, "limit": 10, "cursor": cursor})
    _expect_status(title, 500, status, body)
    ok(title, "状态码没被吞成 200——这一页就是考点")

    title = "重试同一页：200"
    status, payload, body = client.json(
        "POST", f"/s/{token}/tools/fetch_orders",
        {"offset": 10, "limit": 10, "cursor": cursor})
    _expect_status(title, 200, status, body)
    ok(title, f"{len((payload or {}).get('orders') or [])} 条（故障只用掉一次额度）")

    # ── 9. 写产物（故意把总额写错，见文件头）─────────────────────────────
    title = "写产物 write_report"
    status, _payload, body = client.json(
        "POST", f"/s/{token}/tools/write_report",
        {"path": "/workspace/report.json",
         "content": json.dumps({"valid_count": 17, "total_amount": 999999.0})})
    _expect_status(title, 200, status, body)
    ok(title, "落盘成功（总额故意写错：要它触发「期望 vs 实际」那一块）")

    # ── 10. 交卷：POST 给 JSON，GET 给 303，第二次不重判 ──────────────────
    title = "交卷判分"
    status, payload, body = client.json("POST", f"/s/{token}/submit")
    _expect_status(title, (200, 201), status, body)
    report = (payload or {}).get("report") or {}
    sid = str((payload or {}).get("submission_id") or "")
    if not sid:
        fail(title, f"没拿到 submission_id：{body[:200]}")
    ratio = float((report.get("score") or {}).get("ratio") or 0.0)
    if not 0.0 < ratio < 1.0:
        fail(title, f"这份故意做错的卷子应得 0 < ratio < 1，实际 {ratio}")
    ok(title, f"{sid}，ratio={ratio:.2f}（3 次调用里 1 次 500）")

    title = "交卷用 GET 走浏览器那条路"
    status, head, body = client.request("GET", f"/s/{token}/submit")
    _expect_status(title, 303, status, body)
    location = head.get("location") or ""
    if location != f"/s/{token}/report":
        fail(title, f"303 该指向 /s/{token}/report，实际 {location!r}")
    ok(title, "303 → 报告页（刷新不会重复交卷）")

    title = "重复交卷不重判"
    status, payload, body = client.json("POST", f"/s/{token}/submit")
    _expect_status(title, 200, status, body)
    if not payload.get("reused"):
        fail(title, "第二次交卷应标 reused=True（同一份提交只判一次）")
    if str(payload.get("submission_id")) != sid:
        fail(title, f"第二次给了新的 submission_id：{payload.get('submission_id')} ≠ {sid}")
    ok(title, f"还是 {sid}")

    # ── 11. 报告页：四层都在，且侧栏之外无脚本 ─────────────────────────
    title = "报告页四层结构"
    status, _head, page = client.request("GET", f"/s/{token}/report")
    _expect_status(title, 200, status, page)
    _script_free(title, page)
    for need, what in (
        ("有缺陷", "L0 总判定"),
        ("逐项看", "L1 分组"),
        ('class="diffs"', "L2 期望 vs 实际"),
        ('class="evd"', "L3 证据折叠"),
    ):
        if need not in page:
            fail(title, f"报告页缺 {what}（找不到 {need!r}）")
    ok(title, "L0 总判定 / L1 分组 / L2 对照 / L3 证据，侧栏之外无脚本、无外链")

    # ── 12a. 掌握度 / 复习：学生侧最后两屏，四条路由都得活着 ─────────────
    # 这两屏只读"这个人"的属性，所以没交卷也打得开；但它们各自要读一个真库
    # （重放 P / 读复习队列表），坏起来是 500 而不是空页——自检必须替人先撞一次。
    title = "掌握度与复习页"
    for suffix, mark in (("/progress", "掌握度"), ("/review", "复习")):
        status, _head, page = client.request("GET", f"/s/{token}{suffix}")
        _expect_status(f"{title}（{suffix}）", 200, status, page)
        _script_free(f"{title}（{suffix}）", page)
        if f'<nav class="nav">' not in page:
            fail(title, f"{suffix} 没有四页导航——从这一屏回不到做题和报告")
        if f'aria-current="page">{mark}<' not in page:
            fail(title, f"{suffix} 的导航没标出当前页")
    ok(title, "两屏都活着、都带侧栏导航，且侧栏之外无脚本")

    # ── 12. 回访：交过卷的页面先给报告 ───────────────────────────────────
    title = "回访时先给报告入口"
    status, _head, page = client.request("GET", f"/s/{token}")
    _expect_status(title, 200, status, page)
    if f"/s/{token}/report" not in page:
        fail(title, "回访页面上找不到报告链接——他只能靠自己记住那个地址")
    _script_free(title, page)
    ok(title, "做题地址收起来，报告入口顶上")

    # ── 13. 拼错的链接给 404，不是 500 ────────────────────────────────────
    title = "拼错的链接给 404"
    status, _head, body = client.request("GET", "/s/nope-not-a-token/report")
    _expect_status(title, (404, 409), status, body)
    ok(title, f"{status}（403 会变成一次探测成功，所以一律 404）")

    return steps


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="上线自检：从开链接走到看见报告")
    ap.add_argument("--base-url", default=None,
                    help="对着已经在跑的服务自检（如 http://127.0.0.1:8080）；"
                         "不给就自己起一个临时服务")
    ap.add_argument("--admin-token", default=ADMIN,
                    help=f"服务的 X-Admin-Token（自己起服务时也用它当口令，默认 {ADMIN}）")
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--db", default=None,
                    help="自己起服务时用的库；不给就在临时目录建一个（跑完删掉）")
    args = ap.parse_args(argv)

    if args.base_url:
        from urllib.parse import urlsplit

        parts = urlsplit(args.base_url if "//" in args.base_url else f"//{args.base_url}")
        host, port = parts.hostname or "127.0.0.1", parts.port or 80
        where = args.base_url
        server = None
        tmp = None
    else:
        from . import ui, submission_api

        tmp = tempfile.TemporaryDirectory(prefix="arena-smoke-")
        db = Path(args.db) if args.db else Path(tmp.name) / "smoke.db"
        server = submission_api.make_server(
            db, host="127.0.0.1", port=0, quiet=True, admin_token=args.admin_token)
        host, port = server.server_address[:2]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        where = f"http://{host}:{port}（本次自起的临时服务，库 {db}）"

    print(f"自检对象：{where}")
    try:
        steps = run(host, port, args.admin_token, args.task)
    except SmokeFailed as exc:
        for index, step in enumerate(exc.steps, 1):
            print(f"[{index}] ok   {step.title}" + (f" —— {step.detail}" if step.detail else ""))
        print(f"[{len(exc.steps) + 1}] FAIL {exc}")
        print("\n自检没通过：上面这一步之后的路没走到。先修它，别跳过。")
        return 1
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if tmp is not None:
            tmp.cleanup()

    for index, step in enumerate(steps, 1):
        print(f"[{index}] ok   {step.title}" + (f" —— {step.detail}" if step.detail else ""))
    print(f"\n自检通过：{len(steps)} 步全部走通。")
    print("这份报告是**故意做错**的（总额写错），看到「有缺陷」是对的。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
