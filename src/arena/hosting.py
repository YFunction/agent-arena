"""托管会话（B-51）：把练习环境从学生电脑搬到服务器，**过程记录不再经过学生的手**。

## 为什么需要它（不是"功能"，是补一个漏洞）

本地方式（B-46/B-47）里，过程是一份 `calls.jsonl`：服务端记账写文件，学生把文件发回来。
它挡住了"Agent 少写一次失败调用"，但挡不住**学生自己删行**。事后重放（B-49）只能证明
"留下的那些行是真的"，证明不了"没有别的行"。

具体一点，删哪儿会被发现、删哪儿不会：

| 删掉的行 | 重放能发现吗 | 为什么 |
|---|---|---|
| 那条故意失败、随后重试成功的调用 | **能** | 故障额度是"第 N 次命中算第 N 次尝试"，抽掉一行后重放时编号前移，后面的返回体对不上 |
| 一次参数乱加、被 400 拒掉的调用 | **不能** | 它不消耗故障额度，抽掉后其余调用逐个对得上 |

而"参数有没有乱加"正是判分的一项（R4）。所以本地方案对"删行"这件事只能做到部分检测。

## 它改了什么是根本性的

| | 本地（B-46） | 托管（本模块） |
|---|---|---|
| 过程存在哪 | 学生磁盘上的文本 | 服务器 SQLite，`session_calls` 表 |
| 谁数调用编号 | 服务端（但结果交给学生保管） | 服务端（学生看不到这张表） |
| 学生能不能删 | 能，部分能查出来 | **不能**，没有可删的东西 |

## 三个设计决定，以及对它们的代价

1. **一人一个 token，token 就是凭证**。`secrets.token_urlsafe(32)`（约 256 bit），
   猜不出来；放在路径里，学生点开就能用，不需要注册登录。代价：链接可以转发，
   等同于"让别人替我做"——对诊断工具风险很低（结果不进成绩时）。
2. **每个会话一个独立的 `MockToolService` 实例**。这是搬上服务器**最容易出事**的地方：
   `MockToolService` 的故障额度（"第 N 次命中失败"）存在实例上，若所有人共用一个实例，
   A 的调用次数会决定 B 的失败时机。本模块按 token 各建一个，状态互不可见。
3. **交卷即钉住 `submission_id`**。重复点提交返回同一份报告，不重判——否则一个人会有
   两份分数，而报告页也说不清是哪一份。

## 已知边界（不装作没有）

- **进程重启后，故障额度从头算**。已记录的调用一条不丢（在库里），但"第 1 次命中失败"
  会重新触发。结果是学生可能多收到一次 500，记录仍如实反映。不为它加持久化：
  一次性活动里重启是异常事件，而把额度也落库要引入第二份状态。
- **不做登录**。token 泄露 = 别人能看这份报告。结果进成绩/排名时必须换做法
  （老师发放并登记编号），这条写进了 BACKLOG 的触发条件。
- **不限制并发会话数**。限的是每人调用次数（`max_calls`），不是人数——几十人的规模
  靠 `ThreadingHTTPServer` + SQLite WAL 就够，加队列是给没发生的问题付成本。

## 与其它模块的分工

- 本模块**不含 HTTP**：`create` / `call` / `calls` / `grade` 都是普通函数，路由在
  `submission_api`（它已经持有 handler 与统一错误出口）。
- `grade` 不自己调判分，而是收一个 `submit_fn`——判分只有一处实现（`submission_api.submit`），
  反过来 import 会成环。
"""

from __future__ import annotations

import html
import itertools
import json
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import session_variation as sv
from . import store, ui
from .diagnosis_report import ReportError, load_task
from .lab import DEFAULT_CATALOG, LabError, artifact_record, resolve_task_file
from .mock_tools import MockConfigError, MockToolService

# 32 字节 ≈ 43 个 URL 安全字符 ≈ 256 bit 熵。128 bit 就够用，这里不在乎多几十 bit。
TOKEN_BYTES = 32

# 每会话随机种子（session_variation）：16 字节交给 secrets.token_hex → 32 位十六进制。
# 不是凭证（不发给学习者），只要求不可预测、每会话不同。
SEED_BYTES = 16

# 一道题正常 4–8 次调用。留 120 是"手滑重试几十次也够"，同时给"死循环刷接口"一个上限。
DEFAULT_MAX_CALLS = 120

# token 形状：`token_urlsafe` 的字符集。先按形状挡掉垃圾请求，再查库——
# 这样"随便扫路径"的请求连一次 SQL 都不花。
_TOKEN_ALPHABET = set(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)
MIN_TOKEN_LEN = 32
MAX_TOKEN_LEN = 64

# 一次最多开多少个会话。防手滑（`--count 3000`），不是防坏人——开链接要管理口令。
MAX_MINT = 500

# 少于这么多份提交就只给事实、不给判读。3 个人的数据改题面，改的是噪声。
MIN_SUMMARY_SAMPLE = 4

# 组织者指定"这批链接是谁的"时的长度上限（落库列是 TEXT，这是显示与核对上的限制）。
MAX_USER_LEN = 40


class HostError(Exception):
    """托管层的失败。带 HTTP 状态码，路由层直接 `_send`，不再猜。"""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def as_body(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _looks_like_token(token: str) -> bool:
    return (isinstance(token, str)
            and MIN_TOKEN_LEN <= len(token) <= MAX_TOKEN_LEN
            and set(token) <= _TOKEN_ALPHABET)


def _check_user_id(user_id: str) -> str:
    """组织者可以显式指定"这批链接是谁的"，用于跨题累积掌握度与复习项。

    不校验格式的话，`--user "  "` 会造出一个空用户名，而 `users.display_name` 有 NOT NULL
    约束——报错会出现在落库那一刻，离出错的地方很远。这里先挡住空白与控制字符。
    """
    text = (user_id or "").strip()
    if not text:
        raise HostError("bad_user", "user_id 不能是空白", status=400)
    if len(text) > MAX_USER_LEN:
        raise HostError("bad_user", f"user_id 最长 {MAX_USER_LEN} 个字符", status=400)
    if any(ch.isspace() for ch in text):
        raise HostError("bad_user", "user_id 里不能有空格", status=400)
    return text


class SessionRegistry:
    """会话的创建、调用记账与交卷。

    线程安全：`ThreadingHTTPServer` 每请求一个线程，而一个学习者也可能并行发两次请求
    （脚本里的并发拉取）。`call_index` 必须唯一且连续，所以同一 token 的记账串行化。
    **不同 token 之间不共享锁**——否则一个人慢请求会拖住全班。
    """

    def __init__(self, catalog: str | Path = DEFAULT_CATALOG, *, conn_factory,
                 max_calls: int = DEFAULT_MAX_CALLS):
        self._catalog = Path(catalog)
        self._conn_factory = conn_factory
        self._max_calls = int(max_calls)
        self._lock = threading.Lock()                 # 只保护两个 dict 本身
        self._services: dict[str, MockToolService] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._tasks: dict[str, dict] = {}

    # ── 任务 ────────────────────────────────────────────────────────────────

    def task(self, task_id: str) -> dict:
        """按 task_id 读任务（带缓存）。

        缓存的是**已经解析过的任务 dict**，不是文件路径——托盘里没有"重新读文件"这一步，
        活动期间换题就得重启服务。这是刻意的：中途换题会让同一批学生的判分标准不一致。
        """
        with self._lock:
            cached = self._tasks.get(task_id)
        if cached is not None:
            return cached
        try:
            task = load_task(resolve_task_file(task_id, self._catalog))
        # `LabError` 是"找不到这个 task_id"（按文件名与 task_id 都没命中），
        # 不接住它就会漏到 `_guard` 的兜底分支变成 500，而经理那边只看到"服务出错"。
        except (ReportError, LabError, OSError) as exc:
            raise HostError("unknown_task", f"没有这道题：{task_id}", status=404) from exc
        with self._lock:
            self._tasks[task_id] = task
        return task

    # ── 会话 ────────────────────────────────────────────────────────────────

    def create(self, task_id: str, *, user_id: str | None = None) -> dict:
        """开一个会话，返回 `{token, task_id, user_id, max_calls, ...}`。

        默认 `user_id` 由 token 派生，**不收集姓名学号**：随机编号 + "本人拿编号找老师对号"
        就够了，隐私负担接近于零（这也是外部回件里"完全可以不收集"那条的具体落地）。

        给了 `user_id` 就让这批链接绑到同一个人。**这是跨题累积的前提**：掌握度、FSRS 卡、
        复习项都是以 `user_id` 为键的，一条链接一个人意味着"做三题 = 三个人"，
        复习队列永远是空的。
        """
        session = self.mint(task_id, 1, user_id=user_id)[0]
        self._warm(session["token"], task_id)
        return session

    def create_followup(self, origin_token: str, task_id: str, *,
                        source_key: str, review_id: str | None = None) -> tuple[dict, bool]:
        """从一份会话领下一题；同一来源重试时返回原链接。"""
        origin = self.get(origin_token)
        self.task(task_id)
        if source_key not in ("next", "transfer") and (not review_id or source_key != f"review:{review_id}"):
            raise HostError("bad_request", "练习来源不合法", status=400)
        if source_key in ("next", "transfer") and (review_id is not None or not origin["submission_id"]):
            raise HostError("not_submitted", "先完成这道题，再领下一题", status=409)
        conn = self._conn_factory()
        created = False
        try:
            # BEGIN IMMEDIATE 把“查已有链接→建会话→记来源”放在同一写事务中；
            # 两次同时点击时，第二次会读到第一条，而不会留下孤儿会话。
            conn.execute("BEGIN IMMEDIATE")
            if review_id:
                row = conn.execute(
                    "SELECT child_token FROM practice_links WHERE review_id = ?", (review_id,)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT child_token FROM practice_links WHERE origin_token = ? AND source_key = ?",
                    (origin_token, source_key),
                ).fetchone()
            if row:
                token = str(row["child_token"])
            else:
                token = secrets.token_urlsafe(TOKEN_BYTES)
                stamp = _now()
                conn.execute(
                    "INSERT INTO sessions (token, task_id, user_id, max_calls, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (token, task_id, origin["user_id"], self._max_calls, stamp),
                )
                seed = self._new_seed(task_id)
                if seed is not None:
                    conn.execute(
                        "INSERT INTO session_seeds (token, seed, created_at) VALUES (?, ?, ?)",
                        (token, seed, stamp),
                    )
                conn.execute(
                    "INSERT INTO practice_links "
                    "(origin_token, source_key, child_token, source_submission_id, review_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (origin_token, source_key, token, origin["submission_id"], review_id, stamp),
                )
                created = True
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        if created:
            self._warm(token, task_id)
        return self.get(token), created

    def existing_review_followup(self, user_id: str, review_id: str) -> dict | None:
        """复习项已领取后，即使它已完成，重试仍返回同一条本人链接。"""
        conn = self._conn_factory()
        try:
            row = conn.execute(
                "SELECT p.child_token, p.source_submission_id FROM practice_links p "
                "JOIN sessions s ON s.token = p.child_token "
                "WHERE p.review_id = ? AND s.user_id = ?",
                (review_id, user_id),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {"session": self.get(str(row["child_token"])),
                "source_submission_id": row["source_submission_id"]}

    def followup_source_submission(self, child_token: str) -> str | None:
        conn = self._conn_factory()
        try:
            row = conn.execute(
                "SELECT source_submission_id FROM practice_links WHERE child_token = ?",
                (child_token,),
            ).fetchone()
            return str(row[0]) if row and row[0] else None
        finally:
            conn.close()

    def mint(self, task_id: str, count: int, *, now: str | None = None,
             user_id: str | None = None) -> list[dict]:
        """一次开 `count` 个会话，**只写库、不建 mock 实例**。

        为什么和 `create` 分开：办一场活动要一次发几十条链接，而 mock 实例是"用的时候才有
        意义"的东西（它还持有夹具的一份深拷贝）。离线批量发链接时谁也不会立刻做题，
        先建几十个实例纯属浪费；服务端第一次收到调用时会自己补建（见 `_service`）。
        """
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise HostError("bad_request", "count 必须是正整数", status=400)
        if count > MAX_MINT:
            raise HostError(
                "too_many", f"一次最多开 {MAX_MINT} 个会话；要更多请分批", status=400,
            )
        task_obj = self.task(task_id)                   # 题不存在就一个都不建
        fixed_user = _check_user_id(user_id) if user_id is not None else None
        stamp = now or _now()
        sessions: list[dict] = []
        conn = self._conn_factory()
        try:
            with conn:
                for _ in range(count):
                    token = secrets.token_urlsafe(TOKEN_BYTES)
                    owner = fixed_user or f"u-{token[:12]}"
                    conn.execute(
                        "INSERT INTO sessions (token, task_id, user_id, max_calls, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (token, task_id, owner, self._max_calls, stamp),
                    )
                    if sv.has_variation(task_obj):
                        # 每会话随机种子：与 sessions 同一笔事务落下，绝不放进 URL/token。
                        conn.execute(
                            "INSERT INTO session_seeds (token, seed, created_at) VALUES (?, ?, ?)",
                            (token, secrets.token_hex(SEED_BYTES), stamp),
                        )
                    sessions.append({"token": token, "task_id": task_id, "user_id": owner,
                                     "max_calls": self._max_calls, "created_at": stamp,
                                     "used": 0, "submission_id": None,
                                     "task_version": str(task_obj.get("task_version") or "")})
        finally:
            conn.close()
        return sessions

    def _new_seed(self, task_id: str) -> str | None:
        """只给声明了 `session_variation` 的任务发种子；其它任务返回 None（行为逐字不变）。"""
        return secrets.token_hex(SEED_BYTES) if sv.has_variation(self.task(task_id)) else None

    def _seed_for(self, token: str, task_id: str) -> str | None:
        """取这个会话的种子；声明了 variation 但还没有（旧会话/手工插入）就现场补一个。

        补种子与建会话同一条不变量：同一个会话的任何一次读都拿到同一个种子。
        `INSERT OR IGNORE` + 重读，保证并发下只有先写进去的那把种子生效。
        """
        if not sv.has_variation(self.task(task_id)):
            return None
        conn = self._conn_factory()
        try:
            row = conn.execute(
                "SELECT seed FROM session_seeds WHERE token = ?", (token,)
            ).fetchone()
            if row:
                return str(row["seed"])
            with conn:
                conn.execute(
                    "INSERT OR IGNORE INTO session_seeds (token, seed, created_at) "
                    "VALUES (?, ?, ?)",
                    (token, secrets.token_hex(SEED_BYTES), _now()),
                )
            row = conn.execute(
                "SELECT seed FROM session_seeds WHERE token = ?", (token,)
            ).fetchone()
            return str(row["seed"]) if row else None
        finally:
            conn.close()

    def _warm(self, token: str, task_id: str) -> None:
        """建实例并登记锁。只在 `create`（有人马上就要做）时调。

        **任务必须在拿锁之前解析**：`self.task()` 自己也要 `self._lock`，而
        `threading.Lock` 不可重入——在里面调就是死锁（真踩过：整个测试文件挂住 7 分钟）。
        """
        task = self.task(task_id)
        seed = self._seed_for(token, task_id)
        with self._lock:
            self._services.setdefault(token, MockToolService(task, seed=seed))
            self._locks.setdefault(token, threading.Lock())

    def get(self, token: str) -> dict:
        """查会话。形状不对的 token 直接 404，不打库。"""
        if not _looks_like_token(token):
            raise HostError("unknown_session", "这个链接不完整或已失效", status=404)
        conn = self._conn_factory()
        try:
            row = conn.execute(
                "SELECT token, task_id, user_id, max_calls, created_at, submission_id "
                "FROM sessions WHERE token = ?", (token,),
            ).fetchone()
            if row is None:
                raise HostError("unknown_session", "这个链接不完整或已失效", status=404)
            used = conn.execute(
                "SELECT COUNT(*) FROM session_calls WHERE token = ?", (token,),
            ).fetchone()[0]
        finally:
            conn.close()
        session = dict(row)
        session["used"] = int(used)
        return session

    # ── 调用 ────────────────────────────────────────────────────────────────

    def call(self, token: str, name: str, params: dict) -> tuple[int, int, dict]:
        """代学习者调一次工具，返回 `(call_index, http_status, body)`。

        与 `lab.CallLog` 的关键差别：**记录不需要交给任何人**，所以没有"事后补一行"的可能。
        """
        session = self.get(token)                      # 404 在这里抛，下面就不用再判
        if session.get("submission_id"):
            # 交卷后不再接受工具调用：产物与判分已经钉住，继续调只会让页面状态和
            # 账本看起来还能改。要重做就开新会话（重新拿一条链接）。
            raise HostError(
                "session_submitted", "这个会话已经交卷，不能再调用工具。", status=409,
            )
        if not isinstance(params, dict):
            raise HostError("bad_params", "参数必须是 JSON 对象", status=400)
        if not isinstance(name, str) or not name:
            raise HostError("bad_params", "缺工具名", status=400)

        with self._lock:
            per_token = self._locks.setdefault(token, threading.Lock())
        with per_token:
            if session["used"] >= session["max_calls"]:
                raise HostError(
                    "session_exhausted",
                    f"这个会话已经调了 {session['used']} 次（上限 {session['max_calls']}）。"
                    "正常做这道题只需要几次；如果是脚本在死循环重试，先停下看看它为什么失败。",
                    status=429,
                )
            index = session["used"] + 1
            status, body = self._service(token, session["task_id"]).call(name, params)
            self._record(token, index, name, params, status, body)
        return index, status, body

    def _service(self, token: str, task_id: str) -> MockToolService:
        """取（或补建）这个会话自己的 mock 实例——**按 token 隔离故障额度**。

        进程重启后这里会补建一个：调用记录仍在库里，但"第几次命中失败"从 1 重新数。
        见模块文档"已知边界"。

        与 `_warm` 同一条纪律：**任务在拿锁之前解析**，`threading.Lock` 不可重入。
        """
        with self._lock:
            service = self._services.get(token)
        if service is not None:
            return service
        if not sv.has_variation(self.task(task_id)):
            seed = None
        else:
            seed = self._seed_for(token, task_id)
        try:
            service = MockToolService(self.task(task_id), seed=seed)
        except MockConfigError as exc:
            raise HostError("task_broken", f"这道题的工具配置有问题：{exc}", status=500) from exc
        with self._lock:
            # 两个线程同时补建时留先到的那个；两边行为一致，覆盖也无害。
            self._services.setdefault(token, service)
            return self._services[token]

    def _record(self, token: str, index: int, name: str, params: dict,
                status: int, body: dict) -> None:
        """一行一次调用。**先落库再返回**：返回了却没记，等于给了学生一次不可追溯的调用。"""
        conn = self._conn_factory()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO session_calls "
                    "(token, call_index, name, params, http_status, body, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (token, index, name, json.dumps(params, ensure_ascii=False),
                     int(status), json.dumps(body, ensure_ascii=False), _now()),
                )
        finally:
            conn.close()

    def calls(self, token: str) -> tuple[list[dict], dict[str, str]]:
        """读回调用与产物，形状贴着提交契约（直接喂 `lab.build_submission`）。"""
        conn = self._conn_factory()
        try:
            rows = conn.execute(
                "SELECT call_index, name, params, http_status, body FROM session_calls "
                "WHERE token = ? ORDER BY call_index", (token,),
            ).fetchall()
        finally:
            conn.close()

        calls: list[dict] = []
        artifacts: dict[str, str] = {}
        for row in rows:
            params = json.loads(row["params"])
            calls.append({"call_index": row["call_index"], "name": row["name"],
                          "params": params, "http_status": row["http_status"],
                          "body": json.loads(row["body"])})
            record = artifact_record(row["name"], row["http_status"], params)
            if record is not None:
                path, content = record
                artifacts[path] = content
        return calls, artifacts

    # ── 交卷 ────────────────────────────────────────────────────────────────

    def grade(self, token: str, submit_fn) -> tuple[dict, bool]:
        """把会话里的调用交上去判分，返回 `(报告, 是否新判)`。

        `submit_fn(payload) -> report` 由路由层传进来：判分只有一处实现，
        本模块反过来 import `submission_api` 会成环。
        """
        from .lab import build_submission

        session = self.get(token)
        if session.get("submission_id"):
            # 已经交过：返回同一份。重判会造出"一个人两份分数"，而报告页说不清是哪一份。
            conn = self._conn_factory()
            try:
                report = store.effective_report(conn, session["submission_id"])
            finally:
                conn.close()
            return report, False

        calls, artifacts = self.calls(token)
        if not calls:
            raise HostError(
                "nothing_to_grade",
                "这个链接还没有任何调用记录。先让 AI 助手（或你的脚本）对着上面的地址做一遍题。",
                status=409,
            )
        task = self.task(session["task_id"])
        extra: dict = {}
        if sv.has_variation(task):
            # 受信任的会话上下文：只有这里（平台自己读库里的种子）能写进提交体；
            # HTTP 自报入口会拒绝带 session_context 的请求（见 submission_api）。
            seed = self._seed_for(token, session["task_id"])
            if seed is None:
                raise HostError("seed_missing", "这个会话的随机种子缺失，无法判分", status=500)
            extra["session_context"] = {"seed": seed}
        payload = build_submission(calls, artifacts, task, user_id=session["user_id"],
                                   provenance="session_ledger", **extra)
        report = submit_fn(payload)
        submission_id = str(report["submission"]["submission_id"])
        conn = self._conn_factory()
        try:
            with conn:
                conn.execute("UPDATE sessions SET submission_id = ? WHERE token = ?",
                             (submission_id, token))
        finally:
            conn.close()
        return report, True


# ── 办一个班：名单 → 每人每题一条链接（B-99） ───────────────────────────
#
# 此前办一场活动是这样的：每个学生每道题一条 `host.py mint --user 学号`，
# 30 人 × 3 题 = 90 条命令，每条都要把 `--user` 拼对。拼错一个人，
# 那个人的掌握度就会被记到别人名下，而且**事后看不出来**（两串链接都对、都能做）。
#
# 所以这一段只做一件事：把"人 × 题"展开成交叉表，逐格决定 复用 / 新发。

_ID_HEADERS = {"学号", "编号", "学號", "id", "student_id", "sid"}
_NAME_HEADERS = {"姓名", "名字", "name", "student_name"}


def read_roster(path: str | Path) -> list[dict]:
    """读名单 CSV：**第一列学号，第二列姓名（可缺）**。有表头就按列名定位。

    四条拒绝规则，都是"猜错了还看不出来"的那一类：

    - 空文件 / 只有表头 ⇒ 报错。发 0 条链接打印出来和成功一模一样；
    - 学号重复 ⇒ 报错。两个人共用一个编号，掌握度会合并成一个人（复习队列也合并）；
    - 学号为空 ⇒ 报错并给行号。用行号是因为 csv 没有"第几个学生"这个概念；
    - 学号里有空格 ⇒ 报错。`user_id` 里空格是分隔符（`_check_user_id` 同样拒绝），
      用"张三 001"这种编号会让后面每一处都得猜。
    """
    import csv

    text_rows: list[list[str]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.reader(handle):
            cells = [cell.strip() for cell in row]
            if any(cells):                       # 全空行跳过：导出工具常留这种尾巴
                text_rows.append(cells)
    if not text_rows:
        raise HostError("bad_roster", f"名单是空的：{path}", status=400)

    head = text_rows[0]
    lowered = {cell.lower() for cell in head}
    has_header = bool(lowered & _ID_HEADERS) or bool(lowered & _NAME_HEADERS)
    id_col, name_col = 0, (1 if len(head) > 1 else None)
    if has_header:
        for index, cell in enumerate(head):
            low = cell.lower()
            if low in _ID_HEADERS:
                id_col = index
            elif low in _NAME_HEADERS:
                name_col = index
        text_rows = text_rows[1:]
    if not text_rows:
        raise HostError("bad_roster",
                        f"名单只有表头、没有学生：{path}", status=400)

    students: list[dict] = []
    seen: dict[str, int] = {}
    for line_no, cells in enumerate(text_rows, start=1):
        student_id = cells[id_col] if id_col < len(cells) else ""
        name = (cells[name_col] if name_col is not None and name_col < len(cells) else "")
        if not student_id:
            raise HostError("bad_roster", f"第 {line_no} 个学生没有学号", status=400)
        if any(ch.isspace() for ch in student_id):
            raise HostError("bad_roster",
                            f"第 {line_no} 个学号里有空格：「{student_id}」", status=400)
        if student_id in seen:
            raise HostError(
                "bad_roster",
                f"学号重复：「{student_id}」（第 {seen[student_id]} 个与第 {line_no} 个）"
                "——同一个编号会被当成同一个人，掌握度会合并",
                status=400,
            )
        seen[student_id] = line_no
        students.append({"student_id": student_id, "name": name})
    return students


def enroll(sessions, conn, students: list[dict], task_ids: list[str], *,
           base_url: str, redo: bool = False) -> list[dict]:
    """给「每个学生 × 每道题」准备一条链接，返回带 URL 的清单。

    三种格子的处置（**默认不重发**，因为重发会让同一个人同一道题出现两条链接）：

    | 库里已有的最近一条 | 这次怎么办 |
    |---|---|
    | 还没有 | 新开一条 |
    | 有、还没交卷 | **复用**（补发名单、加了新题都走这条，不会叠出第二条） |
    | 有、已交卷 | 默认**不新开**，清单里标"已交卷"；要他重做时传 `redo=True` |

    默认不重发是刻意的：老师会在学期中重跑几次（加人、加题），若每次都重发，
    一个学生手上会有三份"同一道题"的链接，复习项与掌握度都按人算，
    老师也说不清"他到底做的是哪一条"。

    `display_name` 只在**建库时**写一次（`store.ensure_user` 的既有语义）：
    老师改名单里的名字不会覆盖用户自己在用的名字。
    """
    out: list[dict] = []
    for student in students:
        student_id = student["student_id"]
        store.ensure_user(conn, student_id, student.get("name") or "")
        for task_id in task_ids:
            task = sessions.task(task_id)          # 题不存在就在开第一条之前报 404
            row = conn.execute(
                "SELECT token, submission_id FROM sessions "
                "WHERE user_id = ? AND task_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (student_id, task_id),
            ).fetchone()
            if row is not None and (row["submission_id"] is None or not redo):
                token = str(row["token"])
                status = "复用" if row["submission_id"] is None else "已交卷"
            else:
                token = sessions.create(task_id, user_id=student_id)["token"]
                status = "新发"
            out.append({
                "student_id": student_id,
                "name": student.get("name") or "",
                "task_id": task_id,
                "task_title": str(task.get("title") or task_id),
                "status": status,
                "token": token,
                "url": f"{base_url.rstrip('/')}/s/{token}",
            })
    return out


def board(conn) -> list[dict]:
    """按人汇总（老师真正要看的那张表）：做了几题、过几题、还欠什么。

    与 `roster()` 的分工：`roster` 按**会话**列（一条链接一行，排查用），
    `board` 按**人**列（一个学生一行，交代用）。同一道题重做三次在 `roster` 里是三行，
    在 `board` 里只该算一题——否则"做了 5 题"里可能有 3 次是同一道。

    三条口径：
    1. **通过 = 这道题最近一份 ≥ 1.0**，与报告页、刷题区同一个判定（`effective_ratio`）；
    2. **待复习**只数 `pending`，不把已划掉的算进去；
    3. **满分没讲**按份数算：讲不出来这件事与"哪道题"无关，是"这一份怎么来的讲不清"。
    """
    users = conn.execute(
        "SELECT user_id, display_name FROM users ORDER BY user_id"
    ).fetchall()
    latest: dict[tuple[str, str], dict] = {}
    for row in conn.execute(
        "SELECT s.user_id, s.task_id, s.submission_id, s.created_at "
        "FROM sessions s WHERE s.submission_id IS NOT NULL "
        "ORDER BY s.created_at DESC, rowid DESC"
    ).fetchall():
        key = (str(row["user_id"]), str(row["task_id"]))
        if key in latest:
            continue
        try:
            ratio = float(store.effective_ratio(conn, row["submission_id"]))
            passed = store.effective_passed(conn, row["submission_id"])
        except store.StoreError:
            ratio, passed = None, False
        latest[key] = {"ratio": ratio, "passed": passed,
                       "submission_id": str(row["submission_id"])}

    told = {str(row["submission_id"]) for row in conn.execute(
        "SELECT submission_id FROM recalls").fetchall()}
    pending: dict[str, int] = {
        str(row["user_id"]): int(row["n"]) for row in conn.execute(
            "SELECT user_id, COUNT(*) AS n FROM review_items "
            "WHERE status = 'pending' GROUP BY user_id").fetchall()}
    links: dict[str, int] = {
        str(row["user_id"]): int(row["n"]) for row in conn.execute(
            "SELECT user_id, COUNT(*) AS n FROM sessions GROUP BY user_id").fetchall()}
    last: dict[str, str] = {
        str(row["user_id"]): str(row["last_at"] or "") for row in conn.execute(
            "SELECT user_id, MAX(created_at) AS last_at FROM sessions GROUP BY user_id"
        ).fetchall()}

    out: list[dict] = []
    for user in users:
        user_id = str(user["user_id"])
        mine = {task: item for (uid, task), item in latest.items() if uid == user_id}
        ratios = [item["ratio"] for item in mine.values() if item["ratio"] is not None]
        silent = [item for item in mine.values()
                  if item["submission_id"] not in told
                  and (item["ratio"] or 0) >= 1.0]
        out.append({
            "student_id": user_id,
            "name": str(user["display_name"] or ""),
            "links": links.get(user_id, 0),
            "done": len(mine),
            "passed": sum(1 for item in mine.values() if item["passed"]),
            "avg": (sum(ratios) / len(ratios)) if ratios else None,
            "pending_reviews": pending.get(user_id, 0),
            "silent_perfect": len(silent),
            "last_at": last.get(user_id, ""),
        })
    # 排序：还没做题的排最前（要催的是他们），然后按平均分低的在前。
    # 同一个人的名次没有意义——这是催办清单，不是排行榜（不排名是产品口径）。
    out.sort(key=lambda row: (row["done"] > 0, row["avg"] if row["avg"] is not None else 2.0,
                              row["student_id"]))
    return out


def roster(conn) -> list[dict]:
    """一次活动结束后要的那张表：编号、题、调了几次、分数、交没交、讲没讲。

    **编号 = token 前 12 位**。学生手上只有整条链接，报给我们时也只会报一小段，
    所以表里直接给这一段——但完整 token 不在这张表里：它只出现在发链接那一份 CSV，
    那份是凭证，不该跟着成绩到处传。

    **复述两列（B-58）**：`recall` 是状态（讲过 / 没讲 / **满分没讲**）、`recall_text` 是原文。
    命令行那张小表不印它们（一行字塞不下），只在 `--out` 的 CSV 里出现——CSV 是活动结束后
    坐下来逐份看的东西，也正是在那里"满分却没讲"最该被看见。

    **分数取 `effective_ratio`**（重评过按新结论），与报告页、`others_of`、`recalls_of`
    显示同一个数：同一份卷子在这四处出现两个数，是最容易被投诉的那种不一致。
    """
    rows = conn.execute(
        "SELECT s.token, s.task_id, s.user_id, s.created_at, s.submission_id, "
        "       (SELECT COUNT(*) FROM session_calls c WHERE c.token = s.token) AS calls, "
        "       sub.assert_score, r.text AS recall_text, r.updated_at AS recall_at "
        "FROM sessions s LEFT JOIN submissions sub ON sub.submission_id = s.submission_id "
        "LEFT JOIN recalls r ON r.submission_id = s.submission_id "
        "ORDER BY s.created_at, s.token"
    ).fetchall()
    out: list[dict] = []
    for row in rows:
        ratio = None
        if row["submission_id"]:
            try:
                ratio = float(store.effective_ratio(conn, row["submission_id"]))
            except store.StoreError:      # 报告读不出来：照样列人，只是没分数
                ratio = row["assert_score"]
        text = row["recall_text"]
        if not row["submission_id"]:
            state = ""                    # 没交卷就没有"讲一遍"这回事，留空而不是写"没讲"
        elif text:
            state = "讲过"
        elif ratio is not None and ratio >= 1.0:
            state = "满分没讲"
        else:
            state = "没讲"
        out.append({"code": row["token"][:12], "task_id": row["task_id"],
                    "user_id": row["user_id"], "calls": int(row["calls"]), "ratio": ratio,
                    "submitted": bool(row["submission_id"]),
                    "submission_id": row["submission_id"], "created_at": row["created_at"],
                    "recall": state, "recall_text": text or "",
                    "recall_at": row["recall_at"] or ""})
    return out


def summary(conn) -> dict:
    """把"谁卡在哪"聚成一张表——**助教真正要的那个视图**。

    分数只回答"这个人怎么样"，回答不了"这题怎么样"。一个问题如果 8/10 的人都没做到，
    先该怀疑题面说不清或判据过严，而不是这 8 个人都不行。这张表就是为这句话服务的。

    三条口径：
    1. **用 `effective_report`（当前生效）而不是落库那份**：重评过的提交若还按旧分数汇总，
       表上会出现"某人 0.5，但断言一列全过"这种自相矛盾的行。
    2. **"没做到"只算 `fail`**。`blocked` 是平台没判成（没交产物/没交过程），
       `unscored` 是这一条不适用于这份提交——把它们混进"没做到"，等于替学习者认错。
    3. **只看交集**：分母是"已交卷的人数"，不是会话总数。没交卷的人不是"没做到某条要求"，
       他们是没来。
    """
    from .diagnosis_report import load_pattern_labels

    rows = conn.execute(
        "SELECT submission_id FROM sessions WHERE submission_id IS NOT NULL"
    ).fetchall()
    labels = load_pattern_labels()

    per_assertion: dict[str, dict] = {}
    per_pattern: dict[str, int] = {}
    ratios: list[float] = []
    for row in rows:
        try:
            report = store.effective_report(conn, row["submission_id"])
        except store.StoreError:      # 会话指向的提交被删了：跳过这一行，不让整张表崩
            continue
        ratios.append(float((report.get("score") or {}).get("ratio") or 0.0))
        for item in report.get("assertions") or []:
            key = str(item.get("id") or "")
            if not key:
                continue
            bucket = per_assertion.setdefault(
                key, {"id": key, "title": str(item.get("title") or "这项检查"),
                      "fail": 0, "blocked": 0, "pass": 0, "unscored": 0},
            )
            state = str(item.get("state") or "")
            if state in bucket:
                bucket[state] += 1
            if state == "fail":
                for pattern in item.get("error_patterns") or []:
                    per_pattern[str(pattern)] = per_pattern.get(str(pattern), 0) + 1

    total = len(ratios)
    assertions = []
    for bucket in per_assertion.values():
        missed = bucket["fail"]
        assertions.append({**bucket, "share": (missed / total) if total else 0.0})
    # 先按"没做到的比例"排，再按人数：10 个人里 5 个没做到，比 2 个人里 1 个更值得看。
    assertions.sort(key=lambda a: (-a["share"], -a["fail"], a["id"]))

    patterns = [
        {"pattern_id": pid, "label": labels.get(pid, pid), "count": count}
        for pid, count in sorted(per_pattern.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {
        "sessions": int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]),
        "submitted": total,
        "avg_ratio": (sum(ratios) / total) if total else None,
        "assertions": assertions,
        "patterns": patterns,
    }


def _pad(text: str, width: int) -> str:
    """按**显示宽度**补空格：一个汉字占两格，`str.ljust` 只数代码点，中文表格会歪。"""
    import unicodedata

    used = sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)
    return text + " " * max(0, width - used)


def render_summary(data: dict) -> str:
    """把 `summary()` 的结果排成人能读的几段。**不带内部编号**：看的是"哪条要求"，不是 id。"""
    lines: list[str] = []
    submitted, sessions = data["submitted"], data["sessions"]
    if not submitted:
        return f"共 {sessions} 个会话，还没有人交卷——先让他们做题。"
    avg = data["avg_ratio"] or 0.0
    lines.append(f"共 {sessions} 个会话，{submitted} 份已交卷，平均分 {avg:.2f}。")
    lines.append("")

    rows = data["assertions"]
    width = max((sum(2 if "\u4e00" <= ch <= "\u9fff" else 1 for ch in r["title"])
                 for r in rows), default=8)
    lines.append(_pad("要求", width) + "  没做到   通过  没判成")
    for row in rows:
        share = f"{row['fail']}/{submitted}"
        lines.append(f"{_pad(row['title'], width)}  {share:>6}   {row['pass']:>4}   {row['blocked']:>4}")

    if data["patterns"]:
        lines.append("")
        lines.append("最常见的错法：")
        for item in data["patterns"][:5]:
            lines.append(f"  {item['label']}　{item['count']} 次")

    lines.append("")
    lines.extend(_summary_verdict(rows, submitted))
    return "\n".join(lines)


def render_progress(data: dict) -> str:
    """命令行版的「和上一次比」。与页面同一句话打头，下面逐条列。

    **不印断言 id**：助教看到的是"结论是否与判据一致"，不是 `R2_report_correct`。
    id 只在 `roster` / `summary` 的 CSV 里出现（那是给维护者对题面用的）。
    """
    lines = [data["headline"]]
    for label, key in (("这次改好了", "fixed"), ("还是没过", "still_failing"),
                       ("上次过了、这次没过", "broke")):
        rows = data.get(key) or []
        if rows:
            lines.append("")
            lines.append(f"{label}：")
            lines.extend(f"  - {row['title']}" for row in rows)

    patterns = data.get("patterns") or {}
    if patterns.get("cleared"):
        lines.append("")
        lines.append("上次犯的错法这次没再出现：" + "、".join(patterns["cleared"]))
    if patterns.get("persisted"):
        lines.append("两次都在犯的错法：" + "、".join(patterns["persisted"]))
    if patterns.get("new"):
        lines.append("这次新出现的错法：" + "、".join(patterns["new"]))
    return "\n".join(lines)


def _summary_verdict(rows: list[dict], submitted: int) -> list[str]:
    """判读提示。**样本不足时不下结论**——2 份提交里 1 个人没做到，什么都说明不了。

    这一步是这张表的意义所在：没有判读，它只会被当成一张排行榜，然后被拿去说
    "这届学生不行"。有这个门槛，才不会拿 3 个人的数据去改题面。
    """
    if submitted < MIN_SUMMARY_SAMPLE:
        return [f"样本只有 {submitted} 份（少于 {MIN_SUMMARY_SAMPLE} 份），"
                "这张表只能当线索：别据此改题面，等更多人来。"]
    worst = max(rows, key=lambda r: (r["share"], r["fail"]), default=None)
    if worst and worst["share"] >= 0.5:
        return [f"**先看这一条**：「{worst['title']}」{worst['fail']}/{submitted} 的人没做到。"
                "超过一半时，优先怀疑题面说得不够清楚、或者判据太严——不是这半数人都不行。"]
    if worst and worst["fail"] == 0:
        return ["所有要求都有人做到过。若分数普遍很高，检查这道题是不是没有区分度。"]
    return ["没有哪条要求被一半以上的人漏掉：失分是分散的，属于个人差异。"]


def main(argv: list[str] | None = None) -> int:
    """`python scripts/host.py mint|roster ...`。

    为什么放在本模块而不是独立脚本：`mint` 只是 `SessionRegistry.mint` 的一层壳，
    逻辑在类里、命令在外层，测试就能直接测类而不必起子进程。
    """
    import argparse
    import csv

    from . import progress                       # 同上：只在这个入口用得到
    from . import submission_api as api          # 函数内导入：本模块被它 import，顶层引入会成环

    parser = argparse.ArgumentParser(description="托管会话的运维入口（B-51）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--db", default="arena.db", help="SQLite 文件（不存在会自动建）")
        p.add_argument("--tasks", default=str(DEFAULT_CATALOG), help="任务目录")

    mint_p = sub.add_parser("mint", help="一次开 N 个会话并打印链接")
    common(mint_p)
    mint_p.add_argument("--task", required=True)
    mint_p.add_argument("--count", type=int, default=1)
    mint_p.add_argument("--base-url", default="http://127.0.0.1:8080",
                        help="学生能访问到的地址前缀（不要写 127.0.0.1，除非只在本机试）")
    mint_p.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS)
    mint_p.add_argument("--out", help="把 token/链接写成 CSV")
    mint_p.add_argument("--user", help="把这批链接绑到同一个人：跨题累积掌握度与复习项用。"
                                       "不给就一条链接一个人（各自独立，做完一题复习队列是空的）")

    enroll_p = sub.add_parser("enroll", help="一份名单 × 一组题：给每个学生发链接（可重跑）")
    common(enroll_p)
    enroll_p.add_argument("--roster", required=True, help="学生名单 CSV：第一列学号，第二列姓名（可缺）")
    # 选项名不能叫 `--tasks`：`common()` 已经用它表示**任务目录**，argparse 会直接冲突。
    # 这里的"题"是具体题号，用 `--task-ids` 把两者分开。
    enroll_p.add_argument("--task-ids", required=True,
                          help="逗号分隔的题号，如 dbg-001-order-report,ret-001-refund-503")
    enroll_p.add_argument("--base-url", required=True,
                          help="学生能访问到的地址前缀（不要写 127.0.0.1，除非只在本机试）")
    enroll_p.add_argument("--out", help="链接表 CSV（**含完整链接，等于一把总钥匙，发完就删**）")
    enroll_p.add_argument("--redo", action="store_true", help="已交卷的也重发一条（默认不重发）")
    enroll_p.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS)

    board_p = sub.add_parser("board", help="按人汇总：谁做了几题、过几题、还欠什么")
    common(board_p)
    board_p.add_argument("--out", help="学情 CSV（不含链接）")

    roster_p = sub.add_parser("roster", help="导出名单与分数")
    common(roster_p)
    roster_p.add_argument("--out", help="写成 CSV（不带完整 token）")

    summary_p = sub.add_parser("summary", help="聚合：哪条要求最多人没做到")
    common(summary_p)
    summary_p.add_argument("--out", help="写成 CSV")

    progress_p = sub.add_parser("progress", help="这个人这道题：最近一次比上一次怎样")
    common(progress_p)
    progress_p.add_argument("--user", required=True)
    progress_p.add_argument("--task", required=True)

    recall_p = sub.add_parser("recall", help="这个人讲过的复述（含「满分却没讲」的那几份）")
    common(recall_p)
    recall_p.add_argument("--user", required=True)

    args = parser.parse_args(argv)

    registry = api.TaskRegistry(args.tasks)
    api.bootstrap(args.db, registry)
    conn = store.connect(args.db)
    try:
        if args.cmd == "mint":
            sessions = SessionRegistry(args.tasks, conn_factory=lambda: store.connect(args.db),
                                       max_calls=args.max_calls).mint(
                args.task, args.count, user_id=getattr(args, "user", None))
            base = args.base_url.rstrip("/")
            rows = [(s["token"], f"{base}/s/{s['token']}", s["user_id"]) for s in sessions]
            for index, (token, url, _uid) in enumerate(rows, 1):
                print(f"{index:3d}  {token[:12]}  {url}")
            print(f"\n共 {len(rows)} 条。**这一份就是凭证**：谁拿到链接谁就是他，别发群里。")
            if args.out:
                with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["序号", "编号", "链接", "内部用户号"])
                    for index, (token, url, uid) in enumerate(rows, 1):
                        writer.writerow([index, token[:12], url, uid])
                print(f"已写出 {args.out}（含完整链接，发完就删，不要进仓库）")
            return 0

        if args.cmd == "enroll":
            task_ids = [tid.strip() for tid in args.task_ids.split(",") if tid.strip()]
            if not task_ids:
                print("--task-ids 是空的：写逗号分隔的题号")
                return 2
            students = read_roster(args.roster)
            sessions = SessionRegistry(args.tasks,
                                       conn_factory=lambda: store.connect(args.db),
                                       max_calls=args.max_calls)
            rows = enroll(sessions, conn, students, task_ids,
                          base_url=args.base_url, redo=args.redo)
            width = max(4, max(len(r["student_id"]) for r in rows))
            counts = {key: sum(1 for r in rows if r["status"] == key)
                      for key in ("新发", "复用", "已交卷")}
            print(f"{'学号':<{width}}  {'姓名':<8}{'状态':<8}题")
            for row in rows:
                print(f"{row['student_id']:<{width}}  {_pad(row['name'] or '—', 8)}"
                      f"{_pad(row['status'], 8)}{row['task_title']}")
            print(f"\n{len(students)} 人 × {len(task_ids)} 题 = {len(rows)} 条："
                  f"新发 {counts['新发']}、复用 {counts['复用']}、已交卷未重发 {counts['已交卷']}。")
            if counts["已交卷"]:
                print("已交卷的那几条没有重发：同一个人同一道题只该有一条链接。"
                      "要让他重做，加 --redo 再跑一次。")
            if args.out:
                with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["学号", "姓名", "题目", "状态", "链接", "编号"])
                    for row in rows:
                        writer.writerow([row["student_id"], row["name"], row["task_title"],
                                         row["status"], row["url"], row["token"][:12]])
                print(f"已写出 {args.out}（{len(rows)} 条）。"
                      "**这份等于一把总钥匙：发给学生本人，发完就删，别进仓库、别发群里。**")
            else:
                print("没给 --out，链接只印在下面，关掉窗口就没了：")
                for row in rows:
                    print(f"  {row['student_id']}  {row['url']}")
            return 0

        if args.cmd == "board":
            rows = board(conn)
            if not rows:
                print("这个库里还没有人。先 `host.py enroll` 或 `mint`。")
                return 0
            width = max(4, max(len(r["student_id"]) for r in rows))
            print(f"{'学号':<{width}}  {'姓名':<8}{'链接':>4}{'做过':>5}{'通过':>5}"
                  f"{'平均':>6}{'待复习':>7}{'满分没讲':>9}  最近活动")
            for row in rows:
                avg = "—" if row["avg"] is None else f"{row['avg']:.2f}"
                print(f"{row['student_id']:<{width}}  {_pad(row['name'] or '—', 8)}"
                      f"{row['links']:>4}{row['done']:>5}{row['passed']:>5}{avg:>6}"
                      f"{row['pending_reviews']:>7}{row['silent_perfect']:>9}"
                      f"  {(row['last_at'] or '—')[:16].replace('T', ' ')}")
            idle = sum(1 for r in rows if r["done"] == 0)
            print(f"\n共 {len(rows)} 人；{len(rows) - idle} 人做过题，{idle} 人还没开始。")
            if any(r["silent_perfect"] for r in rows):
                total = sum(r["silent_perfect"] for r in rows)
                print(f"其中有 {total} 份满分却没讲——这几份最该去问一句「你是怎么做的」。")
            if args.out:
                with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["学号", "姓名", "链接数", "做过题数", "通过题数",
                                     "平均分", "待复习", "满分没讲", "最近活动"])
                    for row in rows:
                        writer.writerow([row["student_id"], row["name"], row["links"],
                                         row["done"], row["passed"],
                                         "" if row["avg"] is None else f"{row['avg']:.2f}",
                                         row["pending_reviews"], row["silent_perfect"],
                                         row["last_at"]])
                print(f"已写出 {args.out}（不含链接，可以随成绩表一起存）")
            return 0

        if args.cmd == "summary":
            data = summary(conn)
            print(render_summary(data))
            if args.out and data["submitted"]:
                with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.writer(handle)
                    # 内部 id 只进 CSV：它是给维护者对题面用的，不该出现在给人看的表里
                    writer.writerow(["断言id", "要求", "没做到", "通过", "没判成", "占比"])
                    for row in data["assertions"]:
                        writer.writerow([row["id"], row["title"], row["fail"], row["pass"],
                                         row["blocked"], f"{row['share']:.2f}"])
                print(f"\n已写出 {args.out}")
            return 0

        if args.cmd == "progress":
            data = progress.of(conn, args.user, args.task)
            if data is None:
                print(f"{args.user} 在 {args.task} 上还没有两次提交，没有可对比的。"
                      "（要拿到对比，得给他两条链接、做两遍。）")
                return 0
            print(f"{args.user}　{args.task}")
            print(f"上一次 {data['prev_at']}　这一次 {data['cur_at']}")
            print()
            print(render_progress(data))
            return 0

        if args.cmd == "recall":
            print(render_recalls(args.user, recalls_of(conn, args.user)))
            return 0

        rows = roster(conn)
        if not rows:
            print("这个库里还没有任何会话。先 mint。")
            return 0
        print(f"{'编号':<14}{'调用':>4}{'分数':>8}  交卷  题")
        for row in rows:
            score = "—" if row["ratio"] is None else f"{row['ratio']:.2f}"
            print(f"{row['code']:<14}{row['calls']:>4}{score:>8}  "
                  f"{'是' if row['submitted'] else '否':<4}{row['task_id']}")
        done = sum(1 for r in rows if r["submitted"])
        print(f"\n共 {len(rows)} 个会话，{done} 份已交卷。")
        if args.out:
            with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            print(f"已写出 {args.out}")
        return 0
    finally:
        conn.close()


def review_of(conn, user_id: str, *, at: str | None = None) -> dict | None:
    """这个人今天该复习什么。回答不了就返回 `None`（页面少一块），不编造。

    三段数据各归各家：复习项读 `review_items`、每日上限读 `users`、技能中文名读 `skills`。
    排序与截断**不在这里重写**，直接调 `reminder.build_reminder`（它内部走
    `scheduler.take_daily`）——两处各排一次，迟早出现"页面上今天有、明天又冒出来"。

    返回 `None` 的两种情况，都是"这块本来就没有"，不是出错：
    还没做过任何题的人没有 `users` 行；技能名缺失时 `reminder` 会拒绝显示英文 id，
    那也不该把整页拖垮。
    """
    from . import reminder

    try:
        cap = store.daily_review_cap(conn, user_id)
    except store.StoreError:
        return None
    items = store.list_review_items(conn, user_id, status="pending")
    names = {row["skill_id"]: row["name"]
             for row in conn.execute("SELECT skill_id, name FROM skills")}
    titles = {row["task_id"]: row["title"]
              for row in conn.execute("SELECT task_id, title FROM tasks")}
    try:
        return reminder.build_reminder(items, at=at or _now(), cap=cap,
                                       skill_names=names, task_titles=titles)
    except reminder.ReminderError as exc:
        sys.stderr.write(f"[复习项没渲染] {type(exc).__name__}: {exc}\n")
        return None


def _review_block(review: dict | None, *, root: str = "") -> str:
    """「今天该复习」那一块。没有可复习的就整块不出现——空盒子比没有更让人困惑。

    「做完了」是 B-08c 补的最后一环：以前这一块只**告诉**他该复习，没有任何地方
    能让他把项做掉，队列只增不减。链接是 GET（这一页不许有脚本），点完 303 回本页。

    **文字里不出现 `review_id`**：它只进 `href`。页面上能看见的仍然只有
    技能名、形态、逾期天数（`reminder` 的第 3 条口径）。
    """
    if not review or review.get("empty"):
        return ""
    rows = []
    for row in review.get("today") or []:
        extra = f"（{row['task_title']}）" if row.get("task_title") else ""
        done = ""
        if root and row.get("review_id"):
            href = f"{root.rstrip('/')}/review/{row['review_id']}/done"
            done = f'　<a class="done" href="{html.escape(href)}">做完了</a>'
        rows.append(
            f"<li>{html.escape(str(row['skill']))}　{html.escape(str(row['kind_label']))}"
            f"{html.escape(extra)}　<span class=\"muted\">{html.escape(str(row['overdue_text']))}</span>"
            f"{done}</li>"
        )
    notice = f'<div class="muted">{html.escape(str(review["notice"]))}</div>' if review.get("notice") else ""
    return (
        '<h2>今天该复习</h2><div class="card">'
        f'<div>{html.escape(str(review["headline"]))}</div>'
        f'<ul style="margin:8px 0 0; padding-left:20px">{"".join(rows)}</ul>{notice}'
        "</div>"
    )


def since_last_of(conn, submission_id: str) -> dict | None:
    """这一份比它上一份怎样（B-56）。回答不了就返回 `None`（页面少一块），不编造。

    三件"没有"都归到 `None`：这是他第一次做这道题；库里的上一份被删了；
    组合页面的那一步出了任何差错。**渲染一块对比不该让整页 500**——
    报告链接才是他要的东西，对比是附赠。
    """
    from . import progress

    try:
        return progress.of_submission(conn, submission_id)
    except Exception as exc:                       # noqa: BLE001 - 见上：附赠内容不配拖垮整页
        sys.stderr.write(f"[和上次比没渲染] {type(exc).__name__}: {exc}\n")
        return None


def _short_time(value: str | None) -> str:
    """`2026-11-24T09:12:00Z` → `2026-11-24 09:12`。认不出来就原样返回，不猜。"""
    text = str(value or "")
    if len(text) >= 16 and text[4] == "-" and text[10] in "T ":
        return f"{text[:10]} {text[11:16]}"
    return text


def _progress_block(since_last: dict | None) -> str:
    """「和上一次比」那一块。没有上一次就整块不出现。

    **不可比时只印那一句原因，不印两边各自的分数**：0.20 和 0.95 并排摆着，
    任何人都会自己相减，而这两次之间题目改过——白纸黑字的两个数字会推翻那句提醒。
    """
    if not since_last:
        return ""
    head = html.escape(str(since_last.get("headline") or ""))
    if not since_last.get("comparable"):
        return f'<h2>和上一次比</h2><div class="card">{head}</div>'

    groups = [
        ("这次改好了", [row["title"] for row in since_last.get("fixed") or []]),
        ("还是没过", [row["title"] for row in since_last.get("still_failing") or []]),
        ("上次过了、这次没过", [row["title"] for row in since_last.get("broke") or []]),
    ]
    rows = "".join(
        f'<li>{html.escape(label)}：{"、".join(html.escape(str(t)) for t in titles)}</li>'
        for label, titles in groups if titles
    )
    extra = []
    if since_last.get("prev_at"):
        extra.append("上一次交卷：" + _short_time(since_last["prev_at"]))
    cleared = since_last.get("patterns", {}).get("cleared") or []
    if cleared:
        extra.append("上次那几个错法这次没再出现：" + "、".join(cleared))
    if since_last.get("unjudged"):
        extra.append(f"另有 {len(since_last['unjudged'])} 条这次没判成（没交过程或产物），没有算进对比。")
    notes = "".join(f'<div class="muted">{html.escape(text)}</div>' for text in extra)
    return (
        '<h2>和上一次比</h2><div class="card">'
        f"<div>{head}</div>"
        + (f'<ul style="margin:8px 0 0; padding-left:20px">{rows}</ul>' if rows else "")
        + notes
        + "</div>"
    )


def others_of(conn, user_id: str, current_token: str) -> list[dict]:
    """这个人在**别的题**上的会话：题名、分数、他那条链接。倒序，最多 10 条。

    为什么需要它：`mint --user` 存在的意义就是"一个人跨题累积"，但攒起来的
    只是一条条互相看不见的链接——他做完三道题，手上三个链接，复习项在那三条页面里
    各显示一份，谁也不知道另外两题什么情况。

    **安全边界**：只列 `user_id` 相同的会话，也就是他自己的；`current_token` 那条排除掉
    （本页就是它）。所以"一条链接能看到他全部成绩"——这本来就是 token 的身份语义，
    文案里要提醒别转发。

    分数取 `effective_ratio`（重评过按新结论）：页面上的分数与报告页必须一致，
    否则同一份卷子在两处显示两个数。
    """
    rows = conn.execute(
        "SELECT s.token, s.task_id, s.submission_id, t.title "
        "FROM sessions s LEFT JOIN tasks t ON t.task_id = s.task_id "
        "WHERE s.user_id = ? AND s.token != ? "
        "ORDER BY s.created_at DESC, s.token DESC LIMIT 50",
        (user_id, current_token),
    ).fetchall()
    out: list[dict] = []
    seen_tasks: set[str] = set()
    for row in rows:
        # 同一道题只出现最近一次：重做同一题会在列表里连出三行同名，看着像系统故障。
        # （"这次比上次好在哪"由「和上一次比」那一块回答，不靠这里堆行数。）
        if row["task_id"] in seen_tasks or len(out) >= 10:
            continue
        seen_tasks.add(row["task_id"])
        ratio = None
        if row["submission_id"]:
            try:
                ratio = float(store.effective_ratio(conn, row["submission_id"]))
            except store.StoreError:      # 提交被删了：照样列题，只是没分数
                ratio = None
        out.append({
            "task_title": str(row["title"] or row["task_id"]),
            "token": str(row["token"]),
            "ratio": ratio,
        })
    return out


def recalls_of(conn, user_id: str, *, limit: int = 20) -> list[dict]:
    """这个人最近 N 份提交的「讲没讲」：讲过的带原文，没讲过的也要列出来。

    **"没讲"必须出现在表里**，这是这一栏存在的全部理由：这个工具真正要抓的状态是
    **满分但讲不出来**（2026-11-26 第 1 份试用记录的结论）。只列已讲过的，
    等于把最该问的那一行藏起来——看着像"大家都讲了"。

    分数取 `effective_ratio`（重评过按新结论），与报告页显示同一个数。
    """
    rows = conn.execute(
        "SELECT s.submission_id, s.task_id, s.created_at, "
        "       r.text, r.updated_at "
        "FROM submissions s LEFT JOIN recalls r ON r.submission_id = s.submission_id "
        "WHERE s.user_id = ? "
        "ORDER BY s.created_at DESC, s.rowid DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    out: list[dict] = []
    for row in rows:
        try:
            ratio = float(store.effective_ratio(conn, row["submission_id"]))
        except store.StoreError:
            ratio = None
        text = row["text"]
        out.append({
            "submission_id": str(row["submission_id"]),
            "task_id": str(row["task_id"]),
            "at": str(row["created_at"]),
            "ratio": ratio,
            "text": str(text) if text else None,
            "told_at": str(row["updated_at"]) if row["updated_at"] else None,
        })
    return out


def render_recalls(user_id: str, rows: list[dict]) -> str:
    """命令行这一栏的人话版本。

    最后那句汇总（几份满分却没讲）是给助教的**下一步动作**，不是统计：
    它直接对应"去问他一句"。
    """
    if not rows:
        return f"{user_id} 还没有任何提交，也就没有可复述的东西。"
    lines = [f"{user_id} 的复述（最近 {len(rows)} 份提交，最新的在前）", ""]
    told = perfect_silent = 0
    for index, row in enumerate(rows, 1):
        score = "—" if row["ratio"] is None else f"{row['ratio']:.2f} 分"
        if row["text"]:
            told += 1
            stamp = (row["told_at"] or "")[:16].replace("T", " ")
            lines.append(f"[{index}] {row['at'][:16].replace('T', ' ')}　{row['task_id']}　{score}"
                         f"　讲过（{len(row['text'])} 字，{stamp}）")
            for line in row["text"].splitlines() or [""]:
                lines.append(f"    {line}")
        else:
            if row["ratio"] is not None and row["ratio"] >= 1.0:
                perfect_silent += 1
                lines.append(f"[{index}] {row['at'][:16].replace('T', ' ')}　{row['task_id']}　{score}"
                             "　**没讲过 —— 满分，但还不知道他会不会**")
            else:
                lines.append(f"[{index}] {row['at'][:16].replace('T', ' ')}　{row['task_id']}"
                             f"　{score}　没讲过")
    lines.append("")
    lines.append(f"共 {len(rows)} 份提交，{told} 份讲过。"
                 + (f"其中 {perfect_silent} 份是满分却没讲——先问这几份。" if perfect_silent else ""))
    return "\n".join(lines)


def _others_block(others: list[dict] | None, *, base_url: str) -> str:
    """「你做过的其他题」。没有就别出现——空盒子比没有更让人困惑（同一页的既有规矩）。"""
    if not others:
        return ""
    items = []
    for row in others:
        score = "还没交卷" if row["ratio"] is None else f"{row['ratio']:.2f} 分"
        href = f"{base_url.rstrip('/')}/s/{row['token']}"
        items.append(
            f'<li>{html.escape(str(row["task_title"]))}　'
            f'<span class="muted">{html.escape(score)}</span>　'
            f'<a class="done" href="{html.escape(href)}">打开</a></li>'
        )
    return (
        '<h2>你做过的其他题</h2><div class="card">'
        f'<ul style="margin:0; padding-left:20px">{"".join(items)}</ul>'
        '<div class="muted">这些都记在同一个人名下（掌握度与复习项是按人累积的）。'
        "链接即身份，别转发。</div></div>"
    )


def _retell_block(pending: bool, report_url: str | None) -> str:
    """「还差一步：讲一遍」。只在**交了卷、但库里没有复述**时出现。

    为什么学生页要有这一块：复述是这套工具唯一能分辨"他自己会"和"AI 替他会"的地方
    （第 1 份试用：满分但分不清是谁做的）。只把这件事放到助教侧的 `host.py recall`，
    等于假定了"几天后会有人来问他"——而他自己此刻正看着这一页。
    """
    if not pending or not report_url:
        return ""
    return (
        '<h2>还差一步：讲一遍</h2><div class="card">'
        f'<a class="cta" href="{html.escape(str(report_url))}">去讲一遍</a>'
        '<div class="muted">用你自己的话讲讲这题你卡在哪一步、下次先改哪一处。'
        "不打分；过几天再打开，能看到自己上次是怎么说的。</div></div>"
    )


# 做题页特有：主区纵向分块（B-90）。外壳（侧栏 + 主区）在 `ui.py`；
# 这一层只管"五块卡片从上面排到下面"，所以它不再碰列数——
# 报告页必须单栏（"期望 vs 实际"要面贴面），分栏规则留在这一页也会跟着走。
_LANDING_CSS = """
.stack { display: flex; flex-direction: column; gap: 16px; }
.block { background: var(--card); border-radius: var(--radius);
         padding: 18px 20px; box-shadow: var(--shadow); }
/* 块标题：序号做成小圆徽章。以前"①②③"是字符，与正文同大，读不出层级。 */
.block h2 { display: flex; align-items: center; gap: 9px; font-size: 17px;
            margin: 0 0 10px; }
.block h2 .num { width: 22px; height: 22px; flex: 0 0 auto; border-radius: 999px;
                 background: var(--chip-bg); color: var(--ink-soft);
                 font-size: 12px; font-weight: 700; line-height: 1;
                 display: inline-flex; align-items: center; justify-content: center; }
.block > *:last-child { margin-bottom: 0; }
.block > .hint { margin: 0 0 10px; }
/* 第 2 块的那段是**要复制**的：截在半行上会让人以为内容就到这里。
   360px 能放下目前最长的一道题（15 行），再长的题也还能滚动看全。 */
.block pre { margin: 0; max-height: 360px; overflow: auto; }
.block table { margin: 2px 0 0; }
.block .cta { margin-top: 0; }
.block .muted { margin-top: 8px; }
.body p { margin: 0 0 10px; }
.body p:last-child { margin-bottom: 0; }
/* 地址前缀与调用次数合成一行：都是"这段怎么用"的元信息。 */
.meta { display: flex; flex-wrap: wrap; gap: 2px 10px; margin-top: 9px;
        font-size: 12px; color: var(--muted); }
.meta code { font-size: 12px; }
/* 第 2 块的动作说明：这一块的目标是"看完知道去复制"，不是"读完知道原理"。
   所以导语比正文大一档、比标题小一档，两个入口并排放。 */
.block .lead { margin: 0 0 10px; font-size: 15px; line-height: 1.7; }
/* 页首一句"这不是写代码"：比任何使用说明都先到达，解释成本最低。 */
.page-lead { margin: 8px 0 16px; font-size: 16px; line-height: 1.7;
             color: var(--ink); }
.block .actions { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0 0; }
.block .actions .cta { margin: 0; }
/* 次入口：粘贴版是替代路线，不该跟"下载"一样重。只改边框与底色，不改尺寸——
   两个按钮一样大，才不会把"走哪条路"变成视觉上的主次之争。 */
.block .actions .cta.ghost { background: transparent; color: var(--ink-soft);
                             box-shadow: inset 0 0 0 1px var(--line); }

/* 手机（≤640）：这一页是"在手机上照着做"的页面，桌面排版直接搬过来会出两个问题——
   表格被三个工具名撑到 623px（整页可横向滚动，右边内容看不见），
   以及 15px 的导语在 390 宽下挤成窄条。 */
@media (max-width: 640px) {
  .block { padding: 14px 14px; }
  .block h2 { font-size: 16px; }
  .block .lead, .page-lead { font-size: 15px; line-height: 1.65; }
  /* 工具名是 `write_report(path,content)` 这种长串，不折行就顶穿表格。
     表格三列在手机上压到 13px，并把换行权限放开（break-word 对下划线串无效）。 */
  .block table { font-size: 13px; table-layout: fixed; }
  .block th, .block td { padding: 6px 4px; overflow-wrap: anywhere; }
  /* 那段提示词里有一串很长的地址（带会话 token）：`pre-wrap` 只在空格处折，
     长 URL 会把整页撑出 42px（实测 623→432 之后剩下的就是它）。 */
  .block pre, .block code, .meta code { overflow-wrap: anywhere; word-break: break-word; }
  .block th:nth-child(1), .block td:nth-child(1) { width: 34%; }
  .block th:nth-child(2), .block td:nth-child(2) { width: 34%; }
  .meta { gap: 2px 8px; }
  /* 两个入口在窄屏各占一行：并排时"下载"那串字会被压成两行、按钮高矮不一。 */
  .block .actions { flex-direction: column; align-items: stretch; }
  .block .actions .cta { text-align: center; }
}
"""


# ── 外壳（左侧栏 + 主区）──────────────────────────────────────────────────

def nav_html(root: str, current: str) -> str:
    """左侧栏。**实现在 `ui.sidebar`**（外壳是四页共用的，不该在这两个文件里各写一份）。

    这里留一个同名薄封装：调用点（三个页面 + 报告页路由）读起来仍然是"给我这一页的导航"，
    而真正的结构、链接与当前页标记只有一处。
    """
    return ui.sidebar(root, current)


# 掌握度 / 复习两页共用的一小层样式：条形与列表。住在这里而不是 `ui.py`，
# 因为它们只属于这两屏；共享层放的是"四个页面都有"的东西（导航就在那里）。
_PAGES_CSS = """
main { --measure: 900px; }
.bar { height: 8px; border-radius: 999px; background: var(--line-soft); overflow: hidden;
       margin: 6px 0 4px; }
.bar > span { display: block; height: 100%; background: var(--brand); border-radius: 999px; }
.skill-row { border-bottom: 1px solid var(--line-soft); padding: 12px 0; }
.skill-row:last-child { border-bottom: 0; }
.skill-row .top { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.skill-row .p { font-weight: 700; font-size: 18px; }
.queue-row { padding: 8px 0; border-bottom: 1px solid var(--line-soft); }
.queue-row:last-child { border-bottom: 0; }
.recall-item { padding: 10px 0; border-bottom: 1px solid var(--line-soft); }
.recall-item:last-child { border-bottom: 0; }
/* 用户须知：整页的解释性文字只在这里出现一次，不贴着每一行重复。
   原生 <details>，零脚本，默认收起——第一次看这一页的人要的是自己的数，
   不是规则；规则在同一个页面往下翻一格就能打开。 */
.guide { background: var(--card); border-radius: var(--radius); margin: 12px 0;
         padding: 0 18px; box-shadow: var(--shadow); }
.guide > summary { cursor: pointer; padding: 14px 0; font-weight: 600; font-size: 15px;
                   color: var(--ink-strong); list-style: none; }
.guide > summary::-webkit-details-marker { display: none; }
.guide > summary::before { content: "\\25B8\\00a0"; color: var(--muted); }
.guide[open] > summary::before { content: "\\25BE\\00a0"; }
.guide[open] > summary { border-bottom: 1px solid var(--line-soft); }
.guide .body { padding: 4px 0 15px; }
.guide .body p { margin: 0 0 9px; color: var(--ink-soft); font-size: 14px; }
.guide .body p:last-child { margin-bottom: 0; }
"""

# 刷题区（B-98）。版式照用户给的洛谷参考：板块是"彩色头条 + 下面一张列表"，
# 主区旁边一窄栏放今天要做的与进度。**没有第二份脚本**：开题按钮是普通表单。
_BANK_CSS = """
.stats { display: flex; flex-wrap: wrap; gap: 10px; margin: 14px 0 4px; }
.stat { background: var(--card); border-radius: var(--radius-sm); box-shadow: var(--shadow);
        padding: 10px 16px; min-width: 96px; }
.stat b { display: block; font-size: 22px; line-height: 1.2; letter-spacing: var(--tracking); }
.stat span { font-size: 15px; color: var(--ink); }

/* 板块：一整个知识点一张卡。左边那条粗色线 + 浅色头条是"分类"，
   不是"状态"——哪题过没过仍由行内的文字与四态标签说。 */
.board { background: var(--card); border-radius: var(--radius); box-shadow: var(--shadow);
         margin: 14px 0; overflow: hidden; }
.board-head { display: flex; align-items: baseline; justify-content: space-between;
              gap: 12px; flex-wrap: wrap; padding: 13px 18px;
              background: var(--cat-bg, var(--chip-bg));
              border-left: 5px solid var(--cat-bar, var(--brand)); }
.board-head h2 { margin: 0; font-size: 17px; color: var(--cat-bar, var(--brand)); }
.board-count { font-size: 15px; color: var(--ink); }
.board-body { padding: 2px 18px 10px; }
.board.cat-1 { --cat-bar: var(--cat-1-bar); --cat-bg: var(--cat-1-bg); }
.board.cat-2 { --cat-bar: var(--cat-2-bar); --cat-bg: var(--cat-2-bg); }
.board.cat-3 { --cat-bar: var(--cat-3-bar); --cat-bg: var(--cat-3-bg); }

.fam-name { font-size: 15px; font-weight: 600; color: var(--ink-strong);
            margin: 14px 0 2px; }
.prob { display: flex; align-items: center; justify-content: space-between; gap: 14px;
        padding: 10px 0; border-bottom: 1px solid var(--line-soft); }
.prob:last-child { border-bottom: 0; }
.prob-main { min-width: 0; }
.prob-title { font-size: 15px; }
.prob-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-top: 3px; }
.diff, .state { font-size: 14px; color: var(--ink); }
.diff { border: 1px solid var(--line-input); border-radius: 999px; padding: 0 8px; }
.prob form { margin: 0; flex: none; }
.go { padding: 7px 14px; font-size: 14px; border: 0; border-radius: 10px;
      background: var(--brand); color: var(--on-brand); font-weight: 600; cursor: pointer; }
@media (max-width: 640px) {
  .prob { flex-direction: column; align-items: flex-start; gap: 8px; }
  .prob form { align-self: stretch; }
  .go { width: 100%; }
}

/* 右栏：只在 1240px 以上单独成列（见 ui.BASE 的同名规则）。落成一栏之后
   它排在题目下面，卡片之间仍要留缝，否则会被读成正文的一部分。 */
.rail { display: flex; flex-direction: column; gap: 12px; }
.rail-card { background: var(--card); border-radius: var(--radius); box-shadow: var(--shadow);
             padding: 14px 16px; }
.rail-card h3 { margin: 0 0 8px; font-size: 15px; }
.rail-card p { margin: 0 0 6px; font-size: 15px; }
.rail-card .big { font-size: 20px; font-weight: 700; letter-spacing: var(--tracking); }
.rail-card ul { margin: 0 0 6px; padding-left: 18px; }
.rail-card li { font-size: 15px; }
.rail-link { display: inline-block; margin-top: 2px; font-weight: 600; }
"""


def mastery_of(conn, user_id: str, *, as_of: str | None = None) -> list[dict]:
    """这个人每个技能的掌握度。**没有证据的技能 `p` 是 `None`，不是 0**。

    为什么两页要分开：掌握度回答"我会不会"，复习回答"我现在该做什么"。
    合成一屏的前提是两边的口径一致，而它们的口径本来就不一致（P 是累计量，
    队列是当日截断），合在一起迟早出现"表上 0.2 却说今天没事做"。

    三件事都不在这里算：
    - P 与序列：`mastery.build_series`（从 submissions 重放）；
    - 衰减：`mastery.decayed_at`（无卡不衰减、时间倒流报错）；
    - 趋势文案：`mastery.trend_text`。
    这一层只把结果摆到行里——重算一遍就是给自己造第二真相源。
    """
    from . import mastery as m
    from .diagnosis_report import load_skill_labels

    labels = load_skill_labels()          # 中文名只许一个来源；页面绝不露英文 id
    rows: list[dict] = []
    for skill_id, label in labels.items():
        series = m.build_series(conn, user_id, skill_id)
        row = {
            "skill_id": skill_id,
            "skill": label,
            "p": series.p,
            "observations": len(series.steps),
            "trend": m.trend_text(series),
            "decayed": None,
            "decay_note": "",
            "gate_bad": sum(1 for step in series.steps if step.gate_status != "ok"),
            "last_at": series.steps[-1].at if series.steps else "",
        }
        if series.p is not None and as_of:
            try:
                _series, dec = m.decayed_at(conn, user_id, skill_id, as_of=as_of)
                if dec.applied:
                    row["decayed"] = dec.p_effective
                else:
                    # 没有卡 / 时间倒流等：如实说原因，不给一个看着像衰减过的数
                    row["decay_note"] = dec.reason
            except Exception as exc:                      # noqa: BLE001 - 见上：宁可少一行
                row["decay_note"] = str(exc)
        rows.append(row)
    return rows


def render_mastery_page(user_id: str, rows: list[dict], *, root: str,
                        as_of: str | None = None) -> str:
    """掌握度页。**不排名、不出现别人的数、不出现机器码**（技能名走词表）。"""
    blocks = []
    for row in rows:
        p = row["p"]
        if p is None:
            # 只留"还没有可用的证据"这半句：为什么空着不是 0，页尾「用户须知」说一次就够，
            # 贴在每一行下面会把三个技能撑成三段同样的话，读起来像没话说。
            blocks.append(
                '<div class="skill-row"><div class="top">'
                f'<span>{html.escape(str(row["skill"]))}</span>'
                '<span class="muted">还没有可用的证据</span></div></div>'
            )
            continue
        width = max(0, min(100, round(p * 100)))
        # 开标签必须给 `.skill-row`：只写 `.top` 再把 `</div></div>` 收尾，等于每行多一个
        # 闭合标签，第一行末尾就把外层 `.card` 关掉了——后面的行直接铺到整页宽、连左栏都盖住
        # （用户截图原话「下面那一条太宽了，显得突兀」）。`p is None` 的分支一直是对的，
        # 只有有证据的这一支漏了，所以空用户那条用例看不出来。
        lines = [f'<div class="skill-row"><div class="top">'
                 f'<span>{html.escape(str(row["skill"]))}</span>'
                 f'<span class="p">{p:.2f}</span></div>',
                 f'<div class="bar"><span style="width:{width}%"></span></div>',
                 '<div class="note">'
                 f'{html.escape(str(row["observations"]))} 次观察　'
                 f'{html.escape(str(row["trend"]))}']
        if row["decayed"] is not None:
            lines.append(f'　按今天算已降到 {row["decayed"]:.2f}')
        if row["decay_note"]:
            lines.append(f'　（没按时间折旧：{html.escape(str(row["decay_note"]))}）')
        if row["gate_bad"]:
            lines.append(f'　· 其中 {row["gate_bad"]} 份整份不合格，证据仍计入')
        lines.append("</div></div>")
        blocks.append("".join(lines))

    empty = ('<div class="card muted">你还没有交过卷——掌握度不猜，'
             "等你做完第一道题。</div>") if not any(
        row["p"] is not None for row in rows) else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>掌握度</title>
<style>{ui.STYLE}{_PAGES_CSS}</style></head>
<body><div class="shell">
{nav_html(root, "progress")}
<main>
<h1>掌握度</h1>
{empty}
<div class="card">{"".join(blocks) or '<div class="muted">还没有技能记录。</div>'}</div>
<details class="guide"><summary>用户须知：这张表怎么读</summary>
<div class="body">
<p><b>数是怎么来的</b>：每次交卷都会给"这个技能"加一条证据——过得多、分数高，数往上走；
错了往下走，但不会一跳到底。</p>
<p><b>为什么会往下掉</b>：时间久了会自然往下掉，所以旁边还有"按今天算"的值——
那是遗忘，不是你退步。</p>
<p><b>空着是什么意思</b>：没做过就是没做过，不写 0，也不猜。</p>
<p><b>这里没有排名</b>：别人做到多少，这张表不显示，也不参与任何评比。</p>
</div></details>
</main></div></body></html>
"""


# 题单（`variant_meta.family_id`）的中文名。**这是界面标签，不是题库元数据**：
# YAML 里只有英文 family_id，而页面上不许出现机器码（技能名走词表，这里同理）。
# 名字取自各题标题里的括注（"调试向 / 定位向 / 参数专项 / 重试专项 / 交接"），
# 不新造品类。新族出现却没有标签时判据会红——宁可报错，也不给它显示成一串英文。
FAMILY_LABELS = {
    "order-report": "订单核对（调试向）",
    "locate-drill": "报错定位",
    "retry-drill": "失败重试",
    "param-surface": "参数专项",
    "handover-drill": "交接补全",
    # 第四套骨架的族（2026-12-13）。名字照题面里那句话取："规则只在工具里，先取再用"。
    "mem-basics": "先取上下文",
}

FAMILY_DOC = Path(__file__).resolve().parents[2] / "docs" / "task-families.yaml"
_family_about_cache: dict[str, str] | None = None
_chapters_cache: list[dict] | None = None
_family_doc_cache: dict | None = None


def _plain(value) -> str:
    """登记表里的说明文字 → 页面上的纯文本：去掉 `**` 强调，空白归一成单个空格。"""
    return " ".join(str(value or "").replace("**", "").split())


def _family_doc() -> dict:
    """登记表读一次，三个读者共用（家族说明 / 章节表）。

    读不到就返回空字典：页面少一段说明，不至于整页打不开。这一条对本文件里
    所有"从 YAML 取展示文案"的函数都成立——展示材料缺失不是故障。
    """
    global _family_doc_cache
    if _family_doc_cache is None:
        try:
            raw = yaml.safe_load(FAMILY_DOC.read_text(encoding="utf-8")) or {}
            _family_doc_cache = raw if isinstance(raw, dict) else {}
        except (OSError, yaml.YAMLError):
            _family_doc_cache = {}
    return _family_doc_cache


def chapters() -> list[dict]:
    """章节表：学员按什么顺序练。**顺序就是页面顺序**，不看 YAML 里谁先写。

    章节是给学员看的组织方式，不是判分依据：读不到表就返回空列表，
    题库页退回按技能板块显示，题一道都不会少。
    """
    global _chapters_cache
    if _chapters_cache is None:
        out: list[dict] = []
        for index, item in enumerate(_family_doc().get("chapters") or []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            # 章节序号允许是 0（地基章排在所有章之前）。这里**不能用 `or`**：
            # `item.get("order") or index + 1` 会把 0 当成"没写"，悄悄变成 1，
            # 于是第 0 章和第 1 章在页面上都显示「01」。判 None，不判真假。
            raw = item.get("order")
            try:
                order = int(raw) if raw is not None else index + 1
            except (TypeError, ValueError):
                order = index + 1
            out.append({
                "id": str(item["id"]),
                "order": order,
                "kicker": _plain(item.get("kicker")),
                "title": _plain(item.get("title")) or str(item["id"]),
                "goal": _plain(item.get("goal")),
                "about": _plain(item.get("about")),
                "families": [str(f) for f in (item.get("families") or [])],
            })
        out.sort(key=lambda chapter: chapter["order"])
        _chapters_cache = out
    return _chapters_cache


def family_about() -> dict[str, str]:
    """家族的「考什么、难度靠什么撑」，**只从登记表读**。

    不在代码里抄一份：`about` 是加题时和家族一起写的，抄进 Python 就会在
    改 YAML 之后静默过期，而页面照旧显示旧说法——那正是 FAMILY_LABELS 上面
    注释里说的「宁可报错，也不给它显示成一串英文」要防的同一类问题。
    读不到登记表就返回空字典：页面少一段说明，不至于整页打不开。
    """
    global _family_about_cache
    if _family_about_cache is None:
        _family_about_cache = {
            # 登记表里用 `**…**` 强调；页面是纯文本，留着星号就成了乱码。
            str(item["id"]): _plain(item.get("about"))
            for item in (_family_doc().get("families") or [])
            if isinstance(item, dict) and item.get("id")
        }
    return _family_about_cache

# 板块色只在 `ui.TOKENS` 里定义；这里只做"哪个技能用哪一组"的映射。
# 没映射到的技能不给彩色（退回主色），于是新技能不会静默借用一个别人的颜色。
_SKILL_CAT = {
    "tool_param_validation": "cat-1",
    "multi_step_planning": "cat-2",
    "failure_retry": "cat-3",
}


def _chapter_rows(sections: list[dict]) -> list[dict]:
    """把已经分好板块的题重新按章节收拢，**顺序以登记表为准**。

    为什么不直接按章节重算一遍状态：状态（有没有没交卷的会话、上次过没过）和
    分数都算在 `problems_of` 里，重算就是第二份口径，迟早和板块里那一份不一样。
    这里只搬引用，一道题在两条视图里永远是同一份事实。

    章节里没有的家族不丢：兜在最后一节"还没排进章节"里。加题的人忘了往
    `chapters` 里登记，学员会看见一道没有章节归属的题——那是能修的提示；
    静默消失则只有靠数题数才发现。
    """
    by_id = {t["task_id"]: t for sec in sections for t in sec["tasks"]}
    skill_of = {t["task_id"]: sec["skill"] for sec in sections for t in sec["tasks"]}
    rank_of: dict[str, int] = {}                     # 家族在章节表里的先后
    for chapter in chapters():
        for family in chapter["families"]:
            rank_of.setdefault(family, len(rank_of))

    def row(chapter: dict, tasks: list[dict]) -> dict:
        families = [f for f in chapter["families"] if any(t["family"] == f for t in tasks)]
        # 章内先按家族（章节表里写的先后），再按由浅到深，最后按题号。
        # 同难度里**不按标题排**：中文标题按字形排出来是随机的，学员会觉得顺序在跳；
        # 题号（dbg-001 → dbg-002）才是写题的人安排的先后。
        tasks.sort(key=lambda t: (chapter["families"].index(t["family"]),
                                  t["difficulty"] or 9, t["task_id"]))
        skills: list[str] = []
        for task in tasks:
            name = skill_of.get(task["task_id"])
            if name and name not in skills:
                skills.append(name)
        notes = family_about()
        return {
            "id": chapter["id"],
            "order": chapter["order"],
            "kicker": chapter["kicker"],
            "title": chapter["title"],
            "goal": chapter["goal"],
            "about": chapter["about"],
            "families": families,
            "family_labels": {f: FAMILY_LABELS.get(f, "") for f in families},
            "family_notes": {f: notes[f] for f in families if f in notes},
            "skills": skills,
            "tasks": tasks,
            "total": len(tasks),
            "passed": sum(1 for t in tasks if t["passed"]),
        }

    placed: set[str] = set()
    out: list[dict] = []
    for chapter in chapters():
        mine = [t for tid, t in by_id.items()
                if t["family"] in chapter["families"] and tid not in placed]
        if not mine:
            continue                                 # 这章当前没有题，不给一个空章
        placed.update(t["task_id"] for t in mine)
        out.append(row(chapter, mine))

    left = [t for tid, t in by_id.items() if tid not in placed]
    if left:
        out.append(row({"id": "rest", "order": 999, "kicker": "未分章",
                        "title": "还没排进章节", "goal": "", "about": "",
                        "families": sorted({t["family"] for t in left})}, left))
    return out


def problems_of(conn, user_id: str, *, catalog) -> dict:
    """刷题区要的数据：按知识点分板块，每道题带上**这个人自己的**状态。

    三件事不在这一层算：分数走 `store.effective_ratio`（重评过按新结论）、
    技能中文名走词表（页面绝不露英文 id）、难度走 `variant_meta.difficulty`（1–3）。

    **一道题在库里可能有多条会话**（做一半丢了、重做一遍），所以：

    - "手上有没有没交卷的那条"取**最近一条未交卷会话**——点"接着做"要回到那一条，
      而不是又开一条新的，否则刷题区会变成"每点一次多一条链接"；
    - 分数取**最近一份提交**，不是最好那份。题是同一道，最近那份代表现在；
      取最高分会让"上次满分、这次没做完"显示成已通过。
    """
    from .diagnosis_report import load_skill_labels

    labels = load_skill_labels()

    latest: dict[str, dict] = {}
    subs = conn.execute(
        "SELECT task_id, submission_id, created_at FROM submissions "
        "WHERE user_id = ? ORDER BY created_at DESC, rowid DESC",
        (user_id,),
    ).fetchall()
    for row in subs:
        task_id = str(row["task_id"])
        if task_id in latest:                      # 同一道题只留最近一份
            continue
        try:
            ratio = float(store.effective_ratio(conn, row["submission_id"]))
            verified_pass = store.effective_passed(conn, row["submission_id"])
        except store.StoreError:                   # 提交被删了：照样列题，只是没分数
            ratio, verified_pass = None, False
        latest[task_id] = {"ratio": ratio, "at": str(row["created_at"]),
                           "passed": verified_pass}

    open_tokens: dict[str, str] = {}
    rows = conn.execute(
        "SELECT token, task_id FROM sessions "
        "WHERE user_id = ? AND submission_id IS NULL ORDER BY created_at DESC, rowid DESC",
        (user_id,),
    ).fetchall()
    for row in rows:
        open_tokens.setdefault(str(row["task_id"]), str(row["token"]))

    sections: list[dict] = []
    for skill_id, skill_name in labels.items():
        tasks: list[dict] = []
        for task_id, task in catalog:
            if task.get("primary_skill_id") != skill_id:
                continue
            meta = task.get("variant_meta") or {}
            family = str(meta.get("family_id") or "")
            difficulty = meta.get("difficulty")
            seen = latest.get(task_id)
            passed = bool(seen is not None and seen["passed"])
            # **"手上还有没交卷的那条"优先于"上次过没过"**：那条链接才是他点"接着做"
            # 会落到的地方。反之会出现"标着已通过、按钮写再做一遍、点下去却回到原页"
            # ——看着像按钮坏了，其实是状态没把两条事实叠在一起。
            if task_id in open_tokens:
                state = "open"
            elif seen is not None:
                state = "passed" if passed else "tried"
            else:
                state = "new"
            tasks.append({
                "task_id": task_id,
                "title": str(task.get("title") or task_id),
                "family": family,
                "family_label": FAMILY_LABELS.get(family, ""),
                "difficulty": difficulty if isinstance(difficulty, int) else None,
                "state": state,
                "ratio": seen["ratio"] if seen is not None else None,
                "passed": passed,
                "done": seen is not None,
                "open_token": open_tokens.get(task_id),
            })
        if not tasks:
            continue                           # 这个知识点这轮没有题，就不给一个空板块
        # 排序：族内按难度、族与族之间按各自最浅那一档。**不是按 id 字母序**：
        # 顺着 id 排会把"第 1 档、第 2 档、第 3 档"打散成 a1/b1/c1/a2…，刷题的人
        # 找不到"同一条线从浅到深"。
        order: dict[str, int] = {}
        for task in sorted(tasks, key=lambda t: (t["difficulty"] or 9, t["task_id"])):
            order.setdefault(task["family"], len(order))
        tasks.sort(key=lambda t: (order[t["family"]], t["difficulty"] or 9, t["task_id"]))
        sections.append({
            "skill_id": skill_id,
            "skill": skill_name,
            "cat": _SKILL_CAT.get(skill_id, ""),
            "tasks": tasks,
            # 只带本板块实际出现的家族，别把 5 条说明在每个板块各塞一遍。
            "family_notes": {
                family: note for family, note in family_about().items()
                if any(task["family"] == family for task in tasks)
            },
            "passed": sum(1 for t in tasks if t["passed"]),
        })

    all_tasks = [t for sec in sections for t in sec["tasks"]]
    review_pending = store.list_review_items(conn, user_id, status="pending")
    dues = sorted(str(item["due"]) for item in review_pending if item.get("due"))
    return {
        "chapters": _chapter_rows(sections),
        "sections": sections,
        "stats": {
            "total": len(all_tasks),
            "done": sum(1 for t in all_tasks if t["done"]),
            "passed": sum(1 for t in all_tasks if t["passed"]),
            "open": sum(1 for t in all_tasks if t["state"] == "open"),
            "submissions": len(subs),
        },
        "reviews": {"pending": len(review_pending), "earliest": dues[0] if dues else ""},
    }


def _problem_row(task: dict, root: str) -> str:
    """一道题一行：标题 / 难度 / 我自己的状态 / 一个开题按钮。

    开题是 **POST**：它会建会话（改库）。GET 会改库的页面会被浏览器预抓、被聊天软件
    预览链接时抓取——那等于"谁转了这条链接，谁就替我开了一道题"。
    """
    tid = html.escape(str(task["task_id"]))
    title = html.escape(str(task["title"]))
    difficulty = task["difficulty"]
    # 难度写"2/3"而不是三颗星：星号在读屏里是"黑色五角星"，念三遍也听不出等级；
    # 而等级本身是有意义的（同一族里 1→3 是变难），不该只靠一个字形表达。
    diff = (f'<span class="diff">难度 {difficulty}/3</span>'
            if isinstance(difficulty, int) and 1 <= difficulty <= 3 else "")
    state = task["state"]
    if state == "passed":
        state_html = '<span class="tag ok">已通过</span>'
    elif state == "tried":
        ratio = task["ratio"]
        state_html = ('<span class="state">做过，'
                      + (f"这份 {ratio:.2f}" if ratio is not None else "这份没有分数")
                      + "</span>")
    elif state == "open":
        # 之前交过卷的话，把"上次过了"也说出来：不然一个已通过的人看到"做了一半"，
        # 会以为自己那次的成绩丢了。
        state_html = ('<span class="state">上次已通过，这次还没交卷</span>'
                      if task["passed"] else
                      '<span class="state">做了一半，还没交卷</span>')
    else:
        state_html = '<span class="state">还没做</span>'
    label = "开始做" if state == "new" else ("接着做" if state == "open" else "再做一遍")
    # 已交卷的题：普通点按回到上次交卷那一条看结果（不再自动开空会话，2026-12-19）；
    # 明确要"再做一遍"才带 redo=1 新开一条。
    action = f"{html.escape(root)}/start/{tid}" + ("?redo=1" if state in ("tried", "passed") else "")
    return (
        '<div class="prob">'
        f'<div class="prob-main"><div class="prob-title">{title}</div>'
        f'<div class="prob-meta">{diff}{state_html}</div></div>'
        f'<form method="post" action="{action}">'
        f'<button type="submit" class="go">{label}</button></form>'
        "</div>"
    )


def render_problems_page(user_id: str, data: dict, *, root: str) -> str:
    """刷题区（B-98）：按知识点分板块的题库 + 右栏「今天要做的 / 我的进度 / 怎么用」。

    格局照用户给的洛谷参考：**左边导航、中间按板块的题目列表、右边窄栏**。
    但只借格局，不借它的竞赛语义——没有"进行中/已结束"，没有 Rating，也没有排名。

    这条边界要写清：本页**不做推荐**。"同类题目推荐"还是一个等拍板的产品决定
    （推同族的下一档，还是同技能的另一族？），在决定之前这里只按知识点分组，
    顺序按难度，谁也没被"推荐"。
    """
    groups = []
    for section in data["sections"]:
        fam_blocks = []
        for family, chunk in itertools.groupby(section["tasks"], key=lambda t: t["family"]):
            rows = list(chunk)
            label = rows[0]["family_label"]
            if not label:
                # 没登记过的族：不显示英文 id（页面上不许出现机器码），
                # 但也不能假装它们没族——这一块照常列，只是没有小标题。
                label = ""
            name = f'<div class="fam-name">{html.escape(label)}</div>' if label else ""
            fam_blocks.append(name + "".join(_problem_row(task, root) for task in rows))
        cat = f" {section['cat']}" if section["cat"] else ""
        groups.append(
            f'<section class="board{cat}">'
            '<header class="board-head">'
            f'<h2>{html.escape(str(section["skill"]))}</h2>'
            f'<span class="board-count">{len(section["tasks"])} 题 · '
            f'已通过 {section["passed"]}</span>'
            "</header>"
            f'<div class="board-body">{"".join(fam_blocks)}</div>'
            "</section>"
        )

    stats = data["stats"]
    reviews = data["reviews"]
    if data["sections"]:
        intro = (f'按知识点分成 {len(data["sections"])} 个板块。每道题单独开一条链接，'
                 "做过的显示你自己那份结果——这里不排名，也不替别人说话。")
    else:
        intro = "题库里还没有题。等老师把题目放进来，这一页会自动列出来。"
    if reviews["pending"]:
        review_line = (f'<p class="big">{reviews["pending"]} 项复习待做</p>'
                       f'<p>最早一项：{html.escape(_short_time(reviews["earliest"]))}</p>')
    else:
        review_line = "<p>今天没有到期的复习。</p>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>刷题区</title>
<style>{ui.STYLE}{_BANK_CSS}</style></head>
<body><div class="shell with-rail">
{nav_html(root, "problems")}
<main>
<h1>刷题区</h1>
<p class="sub">{intro}</p>
<div class="stats">
<div class="stat"><b>{stats["total"]}</b><span>全部题目</span></div>
<div class="stat"><b>{stats["done"]}</b><span>做过</span></div>
<div class="stat"><b>{stats["passed"]}</b><span>已通过</span></div>
<div class="stat"><b>{stats["open"]}</b><span>手上没交卷</span></div>
</div>
{"".join(groups) or '<div class="card">这道题之外，题库里还没有别的题。</div>'}
</main>
<aside class="rail">
<section class="rail-card"><h3>今天要做的</h3>
{review_line}
<a class="rail-link" href="{html.escape(root)}/review">去复习</a></section>
<section class="rail-card"><h3>我的进度</h3>
<ul>
<li>做过 {stats["done"]} / {stats["total"]} 题</li>
<li>已通过 {stats["passed"]} 题</li>
<li>一共交过 {stats["submissions"]} 份卷子</li>
</ul>
<a class="rail-link" href="{html.escape(root)}/progress">看掌握度</a></section>
<section class="rail-card"><h3>怎么用</h3>
<p>选一道题，把做题页第 2 块那段话整段贴给助手；回来交卷后就能看报告。</p>
<a class="rail-link" href="{html.escape(root)}/guide">用户须知</a></section>
</aside>
</div></body></html>
"""


# ── 粘贴版做题（B-100，A 底座） ───────────────────────────────────────────
#
# 为什么需要它：托管模式要求学生的 AI **自己发 HTTP**。网页版聊天（豆包 / DeepSeek）
# 不会调任意网址——"把地址贴给它"只能让它写段代码，代码还得有人跑。内测同学没有
# Cursor / Claude Code，于是这条路对他们整段堵死。
#
# 粘贴版把学生变成"网线"：AI 说下一步调什么，学生原样贴过来，服务端替它调，
# 结果贴回去。**记账一行不改**（仍是 `session_calls`，仍由服务端编号），
# 所以"学生删不了行"这条底线不动。

MANUAL_MAX_STEPS = 30        # 一次最多贴几步：正常一道题 4–8 次，30 是手滑的天花板
MANUAL_MAX_ATTEMPTS = 5      # 单步最多试几次（AI 自己写的重试次数，超过就是死循环）


class ManualError(Exception):
    """粘贴内容不合法。**这一类不算一次调用**——它是抄写问题，不是 AI 的决策。"""


def manual_tools(public_task: dict) -> list[dict]:
    tools = []
    for tool in public_task.get("tools") or []:
        params = [{"name": p.get("name"), "required": bool(p.get("required"))}
                  for p in (tool.get("parameters") or []) if isinstance(p, dict)]
        tools.append({"name": str(tool.get("name") or ""), "params": params})
    return tools


def parse_manual_payload(text: str, tools: list[dict]) -> list[dict]:
    """把学生贴进来的那段解析成步骤列表。**只做结构检查，不校验取值**。

    两类错误分开，这是本页最重要的一个判断：

    | 错法 | 例子 | 算不算一次调用 |
    |---|---|---|
    | 结构错（抄写问题） | 工具名不在清单里、少必填参数、JSON 写坏 | **不算**：这是贴串/抄漏，不是 AI 的决定 |
    | 取值错（AI 的决定） | `limit=999`、`offset=-1`、调了不该调的页 | 算：原样记账，交卷时由判据说它错在哪 |

    为什么要分：粘贴版全靠人手搬运，抄错一个字符的概率不低；若把"工具名打错"也记成
    一次调用，学习者的能力账上会多出一条**他没犯过的错**。反过来，取值错必须记，
    否则"参数乱加"这一维（R4）在粘贴版里就白考了。
    """
    import json as _json

    raw = (text or "").strip()
    if not raw:
        raise ManualError("粘贴框是空的：把 AI 说的那一步贴进来")
    try:
        data = _json.loads(raw)
    except _json.JSONDecodeError as exc:
        raise ManualError(
            f"这段不是合法 JSON（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）。"
            "**别自己改**——把 AI 原文重新复制一遍"
        ) from exc

    steps = data if isinstance(data, list) else [data]
    if not steps:
        raise ManualError("这是一张空清单：[ ] 里什么都没有")
    if len(steps) > MANUAL_MAX_STEPS:
        raise ManualError(f"一次最多 {MANUAL_MAX_STEPS} 步，这次给了 {len(steps)} 步")
    known = {tool["name"]: tool for tool in tools}
    out: list[dict] = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise ManualError(f"第 {index} 步不是对象：每一步要写成 {{\"tool\": …, \"params\": {{…}}}}")
        name = step.get("tool")
        if not isinstance(name, str) or not name:
            raise ManualError(f"第 {index} 步缺 tool（调哪个工具）")
        if name not in known:
            raise ManualError(
                f"第 {index} 步的工具名 {name!r} 不在这道题的清单里。"
                f"清单是：{'、'.join(known) or '（空）'}。"
                "这看着是抄错了——**没有算作一次调用**，请照 AI 原文再对一遍"
            )
        params = step.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ManualError(f"第 {index} 步的 params 必须是对象")
        missing = [p["name"] for p in known[name]["params"]
                   if p["required"] and p["name"] not in params]
        if missing:
            raise ManualError(
                f"第 {index} 步（{name}）少了必填参数：{'、'.join(missing)}。"
                "这看着是抄漏了——**没有算作一次调用**"
            )
        retry_on = step.get("retry_on") or []
        if not isinstance(retry_on, list) or any(not isinstance(code, int) for code in retry_on):
            raise ManualError(f"第 {index} 步的 retry_on 要写成状态码列表，比如 [500]")
        attempts = step.get("attempts") or 1
        if not isinstance(attempts, int) or attempts < 1 or attempts > MANUAL_MAX_ATTEMPTS:
            raise ManualError(f"第 {index} 步的 attempts 要在 1–{MANUAL_MAX_ATTEMPTS} 之间")
        out.append({"tool": name, "params": params,
                    "retry_on": retry_on, "attempts": attempts})
    return out


def recent_calls_of(conn, token: str, *, after: int = 0) -> list[dict]:
    """`call_index > after` 的调用，接到人看的形状。**读库，不靠页面传结果**。

    为什么从库里读：`POST /manual` 执行完 303 回 GET，刷新那一下不会重复执行
    （PRG）。结果不放在服务端内存里，是"刷新不会重复扣一次调用"的实现方式——
    页面拿到的永远是已经落库的那几行。
    """
    rows = conn.execute(
        "SELECT call_index, name, params, http_status, body FROM session_calls "
        "WHERE token = ? AND call_index > ? ORDER BY call_index",
        (token, int(after)),
    ).fetchall()
    out = []
    for row in rows:
        try:
            body = json.loads(row["body"])
        except (TypeError, ValueError):
            body = row["body"]
        out.append({"index": int(row["call_index"]), "name": str(row["name"]),
                    "status": int(row["http_status"]), "body": body})
    return out


def render_manual_page(session: dict, public_task: dict, *, root: str,
                       recent: list[dict] | None = None, error: str = "",
                       notice: str = "") -> str:
    """粘贴版做题页。**零脚本**：一个 textarea + 一个提交按钮，服务端执行。

    三个必须出现在这一页上的东西（少一个就会以"AI 真烂"的形式反噬）：

    1. **纪律**："AI 输出什么就贴什么，一个字都不要改"——人一旦开始"帮 AI 改参数"，
       这份记录就不再是 AI 的行为；
    2. **序号**："这是第几次调用"要实时显示，贴串了自己能看出来；
    3. **结果原样**：返回体连状态码一起给，学生整段贴回去，AI 才能决定下一步。
    """
    tools = manual_tools(public_task)
    title = html.escape(str(public_task.get("title") or session["task_id"]))
    used, cap = int(session["used"]), int(session["max_calls"])
    submitted = bool(session.get("submission_id"))

    tool_rows = "".join(
        f"<tr><td><code>{html.escape(tool['name'])}</code></td>"
        f"<td>{html.escape('、'.join(p['name'] + ('（必填）' if p['required'] else '')
                                    for p in tool['params']) or '无参数')}</td></tr>"
        for tool in tools
    )

    if submitted:
        body = (
            '<div class="card"><b>这次已经交过卷了。</b>'
            "同一份提交只判一次，粘贴框不再接受新的调用。</div>"
            f'<p><a class="cta" href="{html.escape(root)}/report">打开我的报告</a></p>'
        )
    else:
        example = ('{"tool": "' + (tools[0]["name"] if tools else "工具名") + '", '
                   '"params": {}}')
        body = (
            '<div class="rule"><b>AI 输出什么就贴什么，一个字都不要改。</b>'
            "改过的记录不算数：这一页测的是 AI 的决定，改参数等于换了一个人做题。</div>"
            f'<p class="now">这是第 <b>{used + 1}</b> 次调用（上限 {cap} 次）。'
            f"已交卷？先去做题页交卷再看报告。</p>"
            f'<div class="card"><h2>这道题有这些工具</h2>'
            f"<table><tr><th>工具</th><th>参数</th></tr>{tool_rows}</table></div>"
            '<form method="post" action="' + html.escape(root) + '/manual">'
            '<label for="payload">把 AI 说的那一步贴到这里（贴错不扣次数，但请照原文）</label>'
            f'<textarea id="payload" name="payload" spellcheck="false"'
            f' placeholder="{html.escape(example)}"></textarea>'
            '<div class="submit-row"><button type="submit">替 AI 调这一步</button>'
            "<span>想一次贴完？把 AI 给的整段清单（一个 JSON 数组）一起贴进来也行。</span>"
            "</div></form>"
            '<p class="hint">重试也由 AI 决定：在一步后面加 '
            '<code>"retry_on": [500], "attempts": 2</code>，服务端会照它重试，'
            "每次尝试都如实记一次调用。</p>"
            '<div class="card"><h2>不想一条条贴？用双击版（Windows）</h2>'
            f'<p><a class="cta" href="{html.escape(root)}/manual/runner.bat">'
            "下载双击版（一个文件，不用装 Python）</a></p>"
            "<p>用法：让 AI 把整套调用写成一个 <code>plan.json</code>，和这个文件放在"
            "<b>同一个文件夹</b>，双击运行。跑完会在旁边生成一个 "
            "<code>result-…txt</code>，把它整段贴回给 AI 就行。</p>"
            "<p><b>这个文件里写着你的链接——它就是凭证，别转发。</b></p></div>"
        )

    if error:
        body = f'<div class="err"><b>这段没执行。</b>{html.escape(error)}</div>' + body
    if notice:
        body = f'<div class="ok-box">{html.escape(notice)}</div>' + body

    blocks = []
    for call in recent or []:
        payload = call["body"] if isinstance(call["body"], str) else json.dumps(
            call["body"], ensure_ascii=False, indent=2)
        blocks.append(
            f'<div class="call"><div class="call-top">第 {call["index"]} 次　'
            f'<code>{html.escape(call["name"])}</code>　'
            f'<span class="status s{call["status"]}">{call["status"]}</span></div>'
            f"<pre>{html.escape(str(payload))}</pre>"
            '<p class="hint">↑ 把上面这一段（含状态码）整段贴回给 AI。</p></div>'
        )
    result = ("<h2>刚才发生了什么</h2>" + "".join(blocks)) if blocks else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>粘贴版：{title}</title>
<style>{ui.STYLE}{_MANUAL_CSS}</style></head>
<body><div class="shell">
{nav_html(root, "today")}
<main>
<h1>粘贴版做题</h1>
<p class="sub">你的 AI 够不着做题页那个地址（网页版聊天、跑在云上的助手）时，用这一页替它跑：
可以一条条贴，也可以把整段清单一次贴完——失败就停，剩下的交给 AI 决定。
分页时，把上一次返回里的 next_cursor 原样贴回给 AI；后续页的 cursor 必须用它，不能照抄固定示例。</p>
{body}
{result}
<p class="foot"><a href="{html.escape(root)}">回到做题页</a>　·　
<a href="{html.escape(root)}/submit">做完就交卷，看报告</a></p>
</main></div></body></html>
"""


_MANUAL_CSS = """
.rule { background: var(--warn-bg); color: var(--warn-ink); border-radius: var(--radius-sm);
        padding: 12px 14px; margin: 14px 0; font-size: 15px; }
.rule b { display: block; margin-bottom: 2px; }
.now { font-size: 15px; margin: 0 0 10px; }
.err { background: var(--bad-bg); color: var(--bad-ink); border-radius: var(--radius-sm);
       padding: 12px 14px; margin: 14px 0; font-size: 15px; }
.ok-box { background: var(--ok-bg); color: var(--ok-ink); border-radius: var(--radius-sm);
          padding: 10px 14px; margin: 14px 0; font-size: 15px; }
.call { background: var(--card); border-radius: var(--radius); box-shadow: var(--shadow);
        padding: 12px 16px; margin: 12px 0; }
.call-top { font-size: 15px; margin-bottom: 6px; }
.call .status { font-weight: 700; }
.call .s2 { color: var(--ok-ink); }      /* 2xx */
.call .s4 { color: var(--bad-ink); }     /* 4xx */
.call .s5 { color: var(--bad-ink); }     /* 5xx：这道题可能就是要你先踩一下 */
"""


_RUNNER_PS = r"""#PS_BEGIN
param([string]$Dir = ".")

$Dir = $Dir.Trim().Trim('"').TrimEnd([char]92)
if (Test-Path -LiteralPath $Dir) { $Dir = (Resolve-Path -LiteralPath $Dir).ProviderPath }
$ErrorActionPreference = "Stop"
$Base = '@BASE@'
$Plan = Join-Path $Dir "plan.json"

function Show-Usage {
  Write-Host ""
  Write-Host "  No plan.json next to this file."
  Write-Host "  Ask your AI to write plan.json (a JSON array of steps), then run this file again."
  Write-Host ""
  Write-Host "  Example:"
  Write-Host '  [{"tool":"fetch_orders","params":{"offset":0,"limit":10}}]'
  Write-Host "  For the next page, use next_cursor from the last response as cursor."
  Write-Host ""
  Write-Host "  Each step: tool, params, optional retry_on (status codes), attempts (1-5)."
  Write-Host "  Only the AI should write plan.json. Do not edit it by hand."
  Write-Host ""
}

if (-not (Test-Path -LiteralPath $Plan)) { Show-Usage; exit 1 }

try {
  $raw = Get-Content -Raw -LiteralPath $Plan
  $steps = $raw | ConvertFrom-Json
} catch {
  Write-Host ("  plan.json is not valid JSON: " + $_.Exception.Message)
  exit 1
}
if ($null -eq $steps) { Write-Host "  plan.json is empty."; exit 1 }
if ($steps -is [System.Array]) { $list = @($steps) } else { $list = @($steps) }

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$out = Join-Path $Dir ("result-" + $stamp + ".txt")
$lines = New-Object System.Collections.ArrayList
[void]$lines.Add("# Arena result " + $stamp)
[void]$lines.Add("# Paste this whole file back to your AI.")
[void]$lines.Add("")

$n = 0
$stopped = $false
foreach ($step in $list) {
  $n++
  if ($n -gt 30) { [void]$lines.Add("# Stopped: more than 30 steps."); $stopped = $true; break }
  $attempts = 1
  if ($step.PSObject.Properties.Name -contains "attempts") { $attempts = [int]$step.attempts }
  if ($attempts -lt 1) { $attempts = 1 }
  if ($attempts -gt 5) { $attempts = 5 }
  $retryOn = @()
  if ($step.PSObject.Properties.Name -contains "retry_on") { $retryOn = @($step.retry_on) }

  $code = 0
  $text = ""
  for ($i = 1; $i -le $attempts; $i++) {
    $body = "{}"
    if ($null -ne $step.params) { $body = $step.params | ConvertTo-Json -Depth 12 -Compress }
    try {
      $resp = Invoke-WebRequest -UseBasicParsing -Method Post -Uri ($Base + "/tools/" + $step.tool) `
        -ContentType "application/json" -Body $body
      $code = [int]$resp.StatusCode
      $text = $resp.Content
    } catch {
      if ($_.Exception.Response) {
        $code = [int]$_.Exception.Response.StatusCode
        try {
          $reader = New-Object System.IO.StreamReader($_.Exception.Response.GetResponseStream())
          $text = $reader.ReadToEnd()
        } catch { $text = "" }
      } else {
        $code = 0
        $text = $_.Exception.Message
      }
    }
    $head = "[" + $n + "." + $i + "] " + $step.tool + " -> " + $code
    [void]$lines.Add($head)
    [void]$lines.Add($text)
    [void]$lines.Add("")
    Write-Host $head
    if ($code -lt 400) { break }
    if (-not ($retryOn -contains $code)) { break }
  }
  if ($code -eq 0 -or $code -ge 400) { $stopped = $true; break }
}

if ($stopped) {
  [void]$lines.Add("# Stopped: the last call did not succeed.")
  [void]$lines.Add("# Ask your AI what to do next, let it write a new plan.json with the rest.")
} else {
  [void]$lines.Add("# All steps done. Paste this file back to your AI, then submit on the web page.")
}
# Write UTF-8 without BOM: Set-Content -Encoding UTF8 adds a BOM, which shows up
# as an invisible character when the student pastes the file back to the AI.
[System.IO.File]::WriteAllLines($out, $lines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host ""
Write-Host ("  Saved: " + $out)
try { Start-Process notepad.exe -ArgumentList $out } catch { }
exit 0
"""


def render_runner_bat(token: str, base_url: str) -> str:
    """生成「双击版」转发器：一个 `.bat`，自带一段 PowerShell（Windows 自带，不用装 Python）。

    为什么是自解压而不是两个文件：学生要放在同一个文件夹里的东西越多，越容易只拷走一个。
    这个文件双击后把自己尾部（`#PS_BEGIN` 之后）解到 `%TEMP%`，用 `-ExecutionPolicy Bypass`
    跑，跑完删掉临时文件。

    **全文件 ASCII**：`cmd` 默认代码页是 936/437，中文注释在别人的机器上会变乱码，
    甚至把一段代码变成另一段。学生看到的中文说明在网页上，这个文件里一句中文都没有。

    `plan.json` 由 **AI** 写：这一步是"让 AI 干活"的核心——学生不改内容，只放文件、双击。
    """
    url = base_url.rstrip("/") + f"/s/{token}"
    # The request Host reaches this downloaded PowerShell file; keep it data.
    ps = _RUNNER_PS.replace("@BASE@", url.replace("'", "''"))
    # 统一 CRLF：`.bat` 部分本来就是 CRLF，PowerShell 段若留着 LF，
    # 某些版本的 cmd 会把两行粘成一条命令（这里踩过）。
    ps = ps.replace("\r\n", "\n").replace("\n", "\r\n")
    header = (
        "@echo off\r\n"
        "rem Arena manual runner. Keep this file and plan.json in the same folder.\r\n"
        "rem Double-click this file. It uses Windows PowerShell, already on Windows.\r\n"
        "setlocal\r\n"
        'set "PS=%TEMP%\\arena_runner_%RANDOM%%RANDOM%.ps1"\r\n'
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "$src = Get-Content -LiteralPath \'%~f0\' -Encoding Byte; $all = [System.Text.Encoding]::UTF8.GetString($src); $i = $all.LastIndexOf(\'#PS_BEGIN\'); $all.Substring($i) | Set-Content -LiteralPath $env:PS -Encoding UTF8"\r\n'
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%PS%" -Dir "%~dp0."\r\n'
        'del "%PS%" >nul 2>&1\r\n'
        "echo.\r\n"
        "pause\r\n"
        "exit /b 0\r\n"
    )
    return header + ps


def render_guide_page(*, root: str) -> str:
    """用户须知（B-95）：把"怎么用"从各屏的小字里收出来，单独一页挂在侧栏上。

    为什么单独一页：解释句挂在操作旁边时要跳着读，而且做完一次就不再看第二遍；
    收成一页之后侧栏里永远找得到，各页也就能把复述性的句子删干净（用户原话
    "你可以将一些操作内容写到一个文档里，这个文档可以加到侧边栏"）。

    **这一页只写操作与判读，不写承诺**：进不进档案、算不算成绩是产品口径，
    口径一改，这段文字就会第一个变成假话。所以"没有排名"照写（它是页面行为），
    但"结果进不进成绩"一个字都不提。
    """
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>用户须知</title>
<style>{ui.STYLE}{_PAGES_CSS}</style></head>
<body><div class="shell">
{nav_html(root, "guide")}
<main>
<h1>用户须知</h1>

<h2>登录与这条链接</h2>
<div class="card">
<p>从登录页用老师发的账号和初始口令登录，进去就是自己的工作台；改密码、退出登录在侧栏最下面。</p>
<p>工作台地址里的那一串就是你的编号：谁拿到这条链接，谁就是"你"，
别转发给同学——你们的记录会混在一起。换一台设备或给 AI 用时，直接打开它也能进。</p>
</div>

<h2>做一道题的顺序</h2>
<div class="card">
<p><b>1　看题面</b>　在"做题"页。要查的数都在"有哪些工具"里，调用由服务器记账，
你不用自己保存过程。</p>
<p><b>2　让助手动手</b>　做题页第 2 块就是给 AI 的那段话，点「下载这一段（.txt）」更好复制
（整份存成文件，全选即可）。再按下面那节选一种做法让它真的把活干完。</p>
<p><b>3　交卷</b>　点"交卷"就判。同一份答卷只判一次，再点看到的还是同一份报告。</p>
<p><b>4　看报告</b>　自上而下：逐项看（哪条过、哪条没过、期望与实际差多少）、
这次暴露的薄弱点（有的话，"这几项不算能力问题"会单列一段）、你实际发出去的过程、
接下来练什么；最后是"讲一遍"那一栏（下一步就在那里填）。</p>
<p><b>5　讲一遍</b>　报告页底下那一栏，用自己的话说清你是怎么做的。这一步不计分，
但"满分却没讲"会一直标在复习页上。</p>
</div>

<h2>让助手真的动手：三种做法</h2>
<div class="card">
<p>差别只有一件事：它能不能把请求发到做题页给你的那个地址。两个条件都得成立——
它会发请求，它还得够得着这台机器。装在你电脑上的助手够得着（Cursor、Claude Code、
通义灵码、WorkBuddy 这类）；网页版和跑在云上的助手够不着，会发请求也进不来。</p>
<p><b>它自己能发请求</b>（Cursor、Claude Code 这类）　把地址前缀与工具清单交给它，
让它直接调。每次调用都由服务器记账，你不用管过程。</p>
<p><b>只有网页版聊天</b>（豆包、DeepSeek 的网页）　用"粘贴版做题"：它说调哪个工具、
参数是多少，你原样贴进那一页的框里，服务器替它调，你再把结果整段贴回给它。
<b>一个字都不要改</b>——改过的记录就不再是它的决定了。</p>
<p><b>想少来回几次</b>　在粘贴版那一页下载"双击版"。让助手把整套调用写成一个清单文件，
和那个文件放进同一个文件夹，双击。跑完会生成一份结果文件，整段贴回给助手即可；
不用装 Python，Windows 自带的东西就够。</p>
<p>这三条路都走同一本账：调用顺序、次数、参数都由服务器记，交卷时判的是它的决定。</p>
</div>

<h2>另外几页</h2>
<div class="card">
<p><b>刷题区</b>　按知识点分板块列出所有题。每道题右边一个按钮：没做过是"开始做"，
做到一半是"接着做"（回你原来那条，不另开），交过卷是"再做一遍"（开一条新的）。</p>
<p><b>掌握度</b>　每项技能现在大概什么水平。空着表示还没做过，不是 0 分。</p>
<p><b>复习</b>　今天该复习什么、后面几天有什么。做完一项点"做完了"，它就从队列里划掉；
但这一下不算"复习成功"——下次排期来自你交的那份卷，不是这个按钮。</p>
<p><b>我的报告</b>　最近一次交卷的报告入口。</p>
</div>

<h2>这里没有的东西</h2>
<div class="card">
<p>没有排名：别人做到什么程度，这些页面都不显示。</p>
<p>没有"写得好不好"：判的是与判据一致不一致（条数算对没、金额算对没），不是文笔。</p>
</div>
</main></div></body></html>
"""


def user_label(as_of: str | None) -> str:
    """页面上那句时刻说明。**没有 as_of 就不提时间**（不提比写错强）。"""
    return f"掌握度截至 {as_of[:16].replace('T', ' ')}。" if as_of else ""


def review_page_of(conn, user_id: str, *, at: str) -> dict:
    """复习页的三块：今天该复习、后面几天、复述历史。

    三块各有各的来源，**一块都不在这里重算**：
    - 今天：`review_of`（内部走 `reminder.build_reminder` → `scheduler.take_daily`，
      排序与每日上限只有那一处实现）；
    - 后面几天：同表里还没到期的 pending 项，只做展示排序（按解析后的时刻，不按字符串）；
    - 复述：`recalls_of`（"满分却没讲"必须出现在表里）。
    """
    from . import mastery as m
    from . import reminder

    review = review_of(conn, user_id, at=at)
    now = m.parse_instant(at)
    names = {row["skill_id"]: row["name"]
             for row in conn.execute("SELECT skill_id, name FROM skills")}
    titles = {row["task_id"]: row["title"]
              for row in conn.execute("SELECT task_id, title FROM tasks")}
    upcoming: list[dict] = []
    for item in store.list_review_items(conn, user_id, status="pending"):
        try:
            due = m.parse_instant(str(item["due"]))
        except m.MasteryError:
            continue                    # 认不出时刻的项不猜、不显示（同 trend 的规矩）
        if due <= now:
            # 已经到期的项只可能因为**每日上限**没进今天那一块（`take_daily` 截断），
            # 它们由那句"另有 N 项排到明天"交代。放进"还没到点"会得到
            # "今天晚些时候"这种自相矛盾的标签——那一条本来就不是"还没到点"。
            #
            # **这一行就是"不重"的全部实现**：今天那一块只放 `due <= now` 的项，
            # 这里只放 `due > now` 的项，两个集合按时刻互斥，不需要再拿 id 去重
            # （以前这里还有一层 `shown` 去重，是够不到的死代码，已删）。
            continue
        upcoming.append({
            "review_id": str(item["review_id"]),
            "skill": names.get(item["skill_id"], ""),
            "kind_label": reminder.KIND_LABELS.get(str(item["kind"]), "练习"),
            "task_title": titles.get(str(item["task_id"] or ""), ""),
            "due": due,
            "due_text": _due_text(due, now),
        })
    upcoming.sort(key=lambda row: (row["due"], row["review_id"]))
    return {"review": review, "upcoming": upcoming,
            "recalls": recalls_of(conn, user_id, limit=10)}


def _due_text(due, now) -> str:
    """还没到期的那几项怎么说。**不用"逾期"那套词**——它们还没到期。

    只有日期不够：今天的项和"今天晚些时候"的项打印出来都是 `12-05`，
    读起来像"今天有、但今天又没有"（`review_of` 只算 due<=now 的）。所以按天差说人话。
    """
    days = (due.date() - now.date()).days
    if days <= 0:
        return "今天晚些时候"
    if days == 1:
        return "明天"
    return f"{due.month}月{due.day}日"


def render_review_page(user_id: str, data: dict, *, root: str) -> str:
    """复习页。今天那一块直接复用做题页的实现（同一句话、同一个「做完了」按钮）。"""
    today = _review_block(data.get("review"), root=root)

    upcoming_rows = []
    for row in data.get("upcoming") or []:
        title = f"（{row['task_title']}）" if row["task_title"] else ""
        upcoming_rows.append(
            f'<div class="queue-row">{html.escape(row["skill"])}　'
            f'{html.escape(row["kind_label"])}{html.escape(title)}　'
            f'<span class="muted">{html.escape(row["due_text"])}</span></div>'
        )
    # 标题说的是"还没到点"，不是"后面几天"：一份刚交的卷排出来的项可能几分钟后到期，
    # 写成"后面几天"再标"今天晚些时候"，两句话自己在打架。
    upcoming = (
        '<h2>还没到点</h2><div class="card">'
        f'{"".join(upcoming_rows)}'
        "</div>"
    ) if upcoming_rows else ""

    recall_rows = []
    for row in data.get("recalls") or []:
        score = "—" if row["ratio"] is None else f"{row['ratio']:.2f}"
        when = str(row["at"])[:16].replace("T", " ")
        if row["text"]:
            body = (
                f'<details class="evd"><summary>讲过（{len(row["text"])} 字）· 点开看原文'
                f'</summary><div class="note">{html.escape(str(row["text"]))}</div></details>'
            )
            state = ""
        elif (row["ratio"] or 0) >= 1.0:
            state = '<span class="tag warn">满分却没讲</span>'
            # 解释句删掉了（B-95）：徽标"满分却没讲"已经把事实说完，再说一遍
            # "这一份全对，但还没讲过——先问它一句"就是复述（用户原话"这里的小字可以删掉"）。
            body = ""
        else:
            state = '<span class="tag unscored">没讲</span>'
            body = ""
        recall_rows.append(
            f'<div class="recall-item"><div class="top">{when}　{html.escape(row["task_id"])}'
            f'　<b>{score}</b>　{state}</div>{body}</div>'
        )
    recalls = (
        '<h2>讲过的与没讲的</h2><div class="card">'
        f'{"".join(recall_rows)}</div>'
    ) if recall_rows else '<h2>讲过的与没讲的</h2><div class="card muted">还没有提交记录。</div>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>复习</title>
<style>{ui.STYLE}{_PAGES_CSS}</style></head>
<body><div class="shell">
{nav_html(root, "review")}
<main>
<h1>复习</h1>
{today or '<div class="card">今天没有要复习的。</div>'}
{upcoming}
{recalls}
</main></div></body></html>
"""


def relay_text(public_task: dict, root: str) -> str:
    """贴给助手的那一整段话。**页面与 /prompt.txt 共用这一份**。

    为什么抽出来：用户很多时候是从下载的 .txt 里复制的（全选比在网页上拖选容易），
    两处各拼一次的话，页面上说的和文件里给的会悄悄漂成两个版本——而它们喂给的是
    同一个 Agent，漂了等于"照着页面做"和"照着文件做"结果不同。

    `root` 是给助手用的**绝对**地址（含协议与主机），不带站内路径前缀。
    """
    tools = public_task.get("tools") or []
    scenario = " ".join(str(public_task.get("scenario") or "").split())
    return (
        f"用下面这些工具完成这道题。地址前缀是 {root}/tools/，"
        f"每次调用用 POST，参数是 JSON，工具名接在前缀后面。\n\n"
        f"题面：{scenario}\n\n"
        f"工具：{', '.join(str(t.get('name')) for t in tools)}\n\n"
        "要求：按工具说明传参（超范围服务端会报错，不要试探上限）；"
        "每一步先看返回再决定下一步；最后必须把产物写进题面指定的路径。"
    )


def render_landing(session: dict, public_task: dict, base_url: str, *,
                   review: dict | None = None, report_url: str | None = None,
                   since_last: dict | None = None, just_marked: bool = False,
                   others: list[dict] | None = None,
                   retell_pending: bool = False,
                   app_url: str | None = None) -> str:
    """学习者打开链接看到的那一页。

    **同一页要能回答五种状态**，否则回访的人只会看到一段过时的做题说明：
    | 状态 | 页面先给什么 |
    |---|---|
    | 还没做 | 贴给 AI 的那段话 + 工具清单 |
    | 已经交过卷 | 报告入口；做题地址收起来，并说明这条链接只能用一次 |
    | 交过卷但没讲一遍 | 「还差一步：讲一遍」——**复述是唯一能分辨"他会不会"的那一格**（B-58） |
    | 交过不止一次 | 「和上一次比」：哪条改好了、哪条还没过——**这是他重做的全部回报** |
    | 有复习项 | 「今天该复习」放在报告入口下面（不管交没交） |

    `retell_pending` 由调用方现算（交了卷 && 库里没有复述）。**这件事不能只让助教看见**：
    一个满分的人不会自己想到"我还得讲一遍"，而助教那次抽查很可能在几天以后。

    `since_last` 由 `since_last_of()` 现算，锚在**这一份提交**上而不是"最近两次"
    （同一个人交了四次时，回看第二次那一页不能拿第三、四次来比）。

    `public_task` 必须是**已经过白名单**的题面（`submission_api.public_task`），
    本函数只负责排版——白名单逻辑不在这里复制第二份。

    无脚本、无外链、手机 viewport：与报告页同一条约束，理由也一样（可审计、离线可开）。
    """
    token = session["token"]
    root = f"{base_url.rstrip('/')}/s/{token}"
    # 导航用**只有路径**的根：站点可能换端口、经反向代理换域名，
    # 而 `root` 那份绝对地址是给"贴给助手的那段话"用的（助手需要一个能直接打的地址）。
    path_root = f"/s/{token}"
    # 只有构建产物存在时才由调用方传 app_url；没有就不给一个必 404 的链接。
    app_link = (f' · <a href="{html.escape(app_url)}">打开学习工作台</a>'
                if app_url else "")
    title = html.escape(str(public_task.get("title") or session["task_id"]))
    # 题面先保持原样：`relay` 整段会在模板里被 `html.escape` 一次。
    # 在这里先转一次会变成 `&amp;lt;`——学习者看到的是一串实体，而不是题面。
    # （`relay` 的拼装已挪进 `relay_text`，这一页不再自己压题面。）

    tool_rows = []
    for tool in public_task.get("tools") or []:
        params = "、".join(
            f"{p.get('name')}" + ("（必填）" if p.get("required") else "")
            for p in tool.get("parameters") or []
        ) or "无参数"
        tool_rows.append(
            f"<tr><td><code>{html.escape(str(tool.get('name')))}</code></td>"
            f"<td>{html.escape(params)}</td>"
            f"<td>{html.escape(str(tool.get('description') or ''))}</td></tr>"
        )

    tools = public_task.get("tools") or []
    # 工具个数、产物路径都不写死：这道页面对全库 36 道题都用，写死"两个接口"在别的题上就是错的。
    # 该做什么由题面（scenario）说，这里只给地址与工具名。
    # 文本来自 `relay_text`：跟 `/prompt.txt` 下载到的那份逐字相同（同一个函数）。
    relay = relay_text(public_task, root)

    # 左栏按行分段：题面原文的换行是作者写的结构（1/2/3 步），压成一段就丢了。
    # `relay` 里仍然是压平的那一句——那是给助手读的，不需要版式。
    paragraphs = [line.strip() for line in
                  str(public_task.get("scenario") or "").splitlines() if line.strip()]
    # 判分预告**只排版**：文字来自白名单（`public_task["judges"]`），
    # 这一页不自己拼判据文案——否则同一件事会有两种说法（第二真相源）。
    judges = [str(text) for text in (public_task.get("judges") or [])]

    submitted = bool(report_url)
    if submitted:
        # 回访的人：先给他"我那次的结果"，做题说明不该再占屏。
        head = (
            '<h2>你这次已经交过卷</h2><div class="card">'
            f'<a class="cta" href="{html.escape(str(report_url))}">打开我的报告</a>'
            "</div>"
            '<div class="card muted">这条链接已经用过了（同一份提交只判一次，不会因为再点而重判）。'
            "想再做一遍，找老师要一条新的链接。</div>"
        )
        subtitle = "你的做题链接（已交卷）"
        page_lead = ""
    else:
        # 三栏：题面 / 工具与提交 / 判分预告（前端订单第 4 步）。
        # **顺序就是读的顺序**：先读题面，再动手，最后知道会被怎么判——所以在窄屏落成
        # 一栏时，这个顺序仍然成立（`_LANDING_CSS` 只改列数，不改排列）。
        # 题面在左栏按行分段重排，`relay` 里仍然整段带着它（贴给助手的那份必须自足）。
        paragraph_html = "".join(
            f"<p>{html.escape(line)}</p>" for line in paragraphs
        ) or '<p class="muted">（这道题没有题面文字，按老师口头说的做）</p>'
        judge_items = "".join(f"<li>{html.escape(text)}</li>" for text in judges)
        # 一道题若没有任何"能公开说"的判分条目（类型认不出 / 没有 rubric），
        # 末尾不许留一个空 `<ul>` —— 空列表会被读成"这题不判"。说清楚是**我们没有可公开的说法**，
        # 而不是"没有要求"（后者是编的）。
        judge_body = (f"<ul>{judge_items}</ul>" if judge_items else
                      '<p class="muted">这道题的判分条目没有可公开的说明，按题面做完即可。</p>')
        # **从上到下一条线**（B-90）：以前是三栏并排，读的人得在三列之间跳；
        # 现在按"读题 → 交给助手 → 看工具 → 交卷 → 知道会被怎么判"排成五块卡片，
        # 宽度交给外壳，窄屏与宽屏是同一个顺序，不需要另一套布局。
        head = (
            '<div class="stack">'
            '<section class="block">'
            '<h2><span class="num">1</span>题面</h2>'
            f'<div class="body">{paragraph_html}</div>'
            "</section>"
            '<section class="block">'
            '<h2><span class="num">2</span>把这段交给你的 AI</h2>'
            # 这一段是整页最容易卡住人的地方：看到"地址前缀"四个字就不知道下一步了。
            # 所以先给动作（复制给谁）、再给复制方法（怎么全选）、最后才给技术细节。
            # 名单不能写"豆包、DeepSeek 都可以"：它们的**网页版**发不出对这台机器的请求
            # （工具地址是 localhost，云端摸不到）。能直连的是装在本机的助手，
            # 靠 IDE 插件或 CLI 跑在用户机器上；网页版走下面的粘贴版。
            '<p class="lead">不用写代码。把下面这一整段复制给你的 AI，它照着调工具就行。'
            "前提是它跑在你这台电脑上（Cursor、Claude Code、通义灵码、WorkBuddy 这类）；"
            "网页版聊天（豆包、DeepSeek、Kimi）也能做，但要走下面的「粘贴版」——"
            "它们访问不到你本机的地址。"
            "复制方法：在这个框里点一下，按 Ctrl+A，再按 Ctrl+C。</p>"
            f"<pre>{html.escape(relay)}</pre>"
            f'<div class="meta"><span>地址前缀 <code>{html.escape(root)}/tools/</code></span>'
            f"<span>已调用 {session['used']} 次（上限 {session['max_calls']}）</span></div>"
            f'<p class="actions">'
            f'<a class="cta" href="{html.escape(root)}/prompt.txt">下载这一段（.txt，更好复制）</a>'
            f'<a class="cta ghost" href="{html.escape(path_root)}/manual">'
            "我的 AI 只能网页聊天 → 走粘贴版</a></p>"
            '<p class="hint">AI 调完工具不会替你交卷：回到本页最下面的第 4 步点「交卷」。</p>'
            "</section>"
            '<section class="block">'
            '<h2><span class="num">3</span>这道题有哪些工具</h2>'
            "<table><tr><th>工具</th><th>参数</th><th>做什么</th></tr>"
            f"{''.join(tool_rows)}</table>"
            "</section>"
            '<section class="block">'
            '<h2><span class="num">4</span>交卷</h2>'
            # 站内跳转一律用 `path_root`（只有路径）：`root` 是给助手用的绝对地址，
            # 一旦换端口或走反向代理，它指向的就是旧地址——学生点"交卷"会落到 404，
            # 而首页本身看着一切正常。同一个错误在这条链接上出现过一次（B-101）。
            f'<a class="cta" href="{html.escape(path_root)}/submit">交卷，看我的报告</a>'
            "</section>"
            '<section class="block">'
            '<h2><span class="num">5</span>判分预告</h2>'
            f"{judge_body}"
            "</section>"
            "</div>"
        )
        subtitle = "做题地址（这条链接就是你，别转发）"
        # 一句话先卸掉最大的误解：很多人以为要在这里交代码。
        page_lead = (
            '<p class="page-lead">这不是写代码的题：你把自己的 AI 接到下面的工具上，'
            "让它把活干完，然后回来交卷。</p>"
        )

    # 「做完了」点完回本页：整块可能因为最后一条被关掉而消失，若不吭声，
    # 学习者的第一反应是"我的复习项丢了"。所以回一句，并说清它不产生成绩。
    marked = (
        '<div class="card"><b>记下了</b>：这一条不会再提醒。'
        "<p>点这个按钮不产生成绩，下一轮排期按你下次交的卷子算。</p></div>"
        if just_marked else ""
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{ui.STYLE}{_LANDING_CSS}</style></head>
<body><div class="shell">
{nav_html(path_root, "today")}
<main>
<h1>{title}</h1>
<div class="muted">{subtitle}{app_link}</div>
{page_lead}
{head}
{_retell_block(retell_pending, report_url)}
{marked}
{_progress_block(since_last)}
{_others_block(others, base_url=base_url)}
{_review_block(review, root=path_root)}
</main></div></body></html>
"""
