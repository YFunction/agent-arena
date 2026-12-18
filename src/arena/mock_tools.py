"""B-03：由任务 YAML 驱动的 mock 工具服务。

## 为什么需要它

在此之前，`raw-*.json` 里的 `trace.tool_calls` 全是**手写**的，
而任务 YAML 里的 `fault_injection`（首次 offset=10 返 500）与
`tools[].mock.pagination`（页大小上限 / 越界返回空 / total 由夹具长度推导）
**没有任何执行者**——`grep -rn fault_injection src/` 只命中 `store.py` 的一个 0/1 列。
也就是说：YAML 写「第一次调用会失败」，但从来没有任何东西真的失败过；
R3（失败重试证据）能满分，只是因为夹具里**恰好**写了一行 error。

本模块把这两块声明变成真的会跑的服务：一个**只实现 YAML 已声明语义**的 mock。

## 刻意不实现的部分（不发明语义）

任务 YAML 只声明了两件与工具行为有关的事：分页语义、故障注入。
其余行为（额外参数要不要拒、缺必填怎么答）**没有任何声明**，所以：

三种回放形态，全部由 `mock` 块声明、彼此互斥：
`fixture_ref` + `pagination`（按 offset 切片）、`fixture_ref` + `lookup`（按某个入参查表）、
`static`（**不看入参**，固定答一段话 —— 对应"问人"：措辞不同，答案相同）。

- 额外参数 → **忽略**（R4「参数越界/多余」是从 trace 判的，不靠服务端拒绝）；
- 缺必填参数 → 返回 `400 missing_param`。这是本模块**自己定的**边界，之所以要定，
  是因为没有它服务端就得假装能分页；已在该行标注「本模块定义，非 YAML 声明」。

**判断依据**：mock 的职责是让 YAML 里写的事真的发生，不是替评测器做判断。
一旦 mock 开始"帮忙判分"，它就变成了第二个真相源。

## 链式游标契约（2026-12-17，dbg-001 族）

`mock.pagination.cursor: {enabled: true}` 打开本契约；它是执行环境行为，**不是计分断言**。
`cursor` 在工具的静态 schema 里始终是**可选**字符串：首页没有前次返回，若写成
`required: true`，R4 会把所有合法首页都误判成缺必填。是否必须带游标只由本服务按请求位置判断。

1. **字段与首页**：请求字段为 `cursor`，响应字段为 `next_cursor`。`offset == offset_base`
   是首页，不需要游标；此时即使带了上一页的游标也忽略（允许「退回首页」这一合法请求）。
2. **下一页**：`offset > offset_base` 时，必须带本服务、本工具此前返回的游标，且游标记录的
   目标 offset 必须等于本次 offset。缺失/空值为 `400 cursor_required`，伪造、跨会话或跨工具为
   `400 invalid_cursor`，游标与 offset 不符为 `400 cursor_offset_mismatch`。
3. **随机与末页**：每个 `MockToolService` 实例就是一个会话；游标用 `secrets.token_urlsafe(24)`
   生成，不能由页号、offset 或时间推出。还有下一页时返回随机 `next_cursor`，最后一页返回
   `next_cursor: null`，不要求客户端再请求一个空页。
4. **重试与作废**：4xx/5xx 都不消耗游标；同一游标可对同一目标页重试。一页成功后旧游标标记
   已用但保留映射，允许幂等重拉同页；重复成功返回同一个后继游标，避免并发/重试制造出分叉链。
   游标不能跳到别的 offset，也不能拿 A 工具的游标调 B 工具。
5. **状态与重置**：映射只在本实例内存里，不落库，随会话销毁。`reset()` 表示开始一份新提交，
   清故障额度时同时清游标；正常重试**不会**调用 `reset()`，所以不会在 500 后断链。

`fault_injection.match` 仍只看 YAML 已声明的 offset/limit（含 `offset_covers`）等字段；游标只负责
开门，不改变故障位、故障次数或 R3 的重试序列。参数面校验先于游标校验，二者都先于故障注入。

## 故障注入的重置时机

`reset_policy: per_submission` ⇒ **每次提交前必须 `reset()`**。
不重置的后果是「上一次用掉的故障额度漏到下一次」——第 3 轮评审 ①-2 记的正是这个缺口：
第二个学习者本该看到 500，却因为额度已被用掉而一次成功，R3 也就测不到重试。
"""

from __future__ import annotations

import copy
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class MockConfigError(ValueError):
    """任务 YAML 的 mock 声明不完整或不自洽：宁可拒跑，也不猜。"""


# 本模块自定义的错误码（**不是** YAML 声明）。加进这个集合才算"说得出原因"，
# 防止以后有人往 body 里塞个新错误串而没人知道它从哪来。
_LOCAL_ERRORS = {
    "missing_param", "unknown_tool", "bad_request", "file_not_found",
    "cursor_required", "invalid_cursor", "cursor_offset_mismatch",
    "unknown_case",
}

CURSOR_PARAM = "cursor"
NEXT_CURSOR_FIELD = "next_cursor"


def _dotted(task: dict, path: str) -> Any:
    """按 `test_inputs.orders_fixture` 这种点路径取值；取不到就报错，不返回 None。"""
    node: Any = task
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise MockConfigError(f"mock 引用的 fixture 路径不存在：{path}（断在 {part}）")
        node = node[part]
    return node


def _match_key(match: dict) -> tuple:
    """把 `{offset: 10}` 变成可哈希键，保持声明顺序。"""
    return tuple(sorted((str(k), json.dumps(v, sort_keys=True)) for k, v in match.items()))


# B-31：`offset_covers: N` 表示「这次请求的页区间 [offset, offset+limit) 覆盖第 N 条」。
# 与 `offset: N`（精确相等）分开，是因为两者语义不同：题面允许 limit 取 1..上限，
# 学习者用 limit=3 分页时 offset 序列是 0/3/6/…，永远不等于 10，故障却不该因此消失。
COVER_KEY = "offset_covers"


def page_int(value: object) -> int | None:
    """分页参数的**唯一**取整口径：能不能算成页号/页大小，只在这里定义（B-68）。

    为什么必须同一处：`_pagination_problem`（决定拒不拒）与 `page_covers`（决定故障注入不注入）
    各写一份时，同一个参数会有两种身份——`int()` 强转说"合法、200 照给"，严格 isinstance 说
    "不算命中、不注入故障"。表现有两种，坏的在后一种：**故障静默消失**，学生看不到考点，
    而系统以为他做对了。2026-12-03 实测：`{"offset": "10"}` 原本 200 + 数据照给。

    bool 先排除：Python 里 `True` 是 int 的子类，`int(True) == 1` 会让 `offset=True` 冒充第 1 页。
    """
    if isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def page_covers(params: dict, point: int) -> bool:
    """`params` 这次请求是否覆盖数据点 `point`（含左端、不含右端）。

    取整走 `page_int`，与服务端同一个口径：`"10"` 就是第 10 页（真实服务端通常强转，
    mock 不该比它更严）。只有**算不成整数**的（缺字段、None、乱字符串）才判「不覆盖」——
    那种请求本来就会被 `_pagination_problem` 400 掉，故障不该注入。
    """
    off = page_int(params.get("offset")) if isinstance(params, dict) else None
    lim = page_int(params.get("limit")) if isinstance(params, dict) else None
    if off is None or lim is None:
        return False
    return off <= point < off + lim


def match_params(match: dict, params: dict) -> bool:
    """`match` 里的每个键都必须满足。支持两种键：`offset_covers` 与精确相等。"""
    for key, want in match.items():
        if key == COVER_KEY:
            # 写成字符串会在 page_covers 里比出 TypeError，报错信息与配置错对不上；
            # 这里直接按配置错 fail closed。
            if isinstance(want, bool) or not isinstance(want, int):
                raise MockConfigError(
                    f"{COVER_KEY} 必须是整数（数据点下标），收到 {want!r}"
                )
            if not page_covers(params, want):
                return False
            continue
        if params.get(key) != want:
            return False
    return True


class ToolSpec:
    """一个工具的已声明语义。缺声明就在构造期报错。"""

    def __init__(self, raw: dict):
        name = raw.get("name")
        if not name:
            raise MockConfigError("tools[] 里有一项没有 name")
        self.name = name
        self.params = {p["name"]: p for p in raw.get("parameters") or []}
        self.additional_allowed = bool(raw.get("additional_properties", True))

        mock = raw.get("mock")
        self.has_mock = bool(mock)
        # round-86（B-05b）：第二种回放形态——按某个入参去夹具字典里取值。
        # 分页是「按 offset 切片」，本形态是「按 path 查表」；两者都只回放夹具，
        # 不判断对错（判断是断言层的事，mock 一旦开始判分就成了第二个真相源）。
        self.lookup = None
        # 第三套骨架（tpl-ask-first）：第三种回放形态——**不看入参**，固定答一段话。
        # 对应"问人"这一动作：真实的值班同事不会因为你措辞不同就答得不一样。
        # 之所以不做成 lookup，是因为 lookup 要求学习者猜中一个键名（topic），
        # 猜不中就 404——那考的是"猜字符串"，不是"意识到该问"。
        self.static_text = None
        # 内容链代表题（2026-12-18）的两种回放形态：
        #   listing —— 一次返回整份夹具（不分页、不注入故障），用作「先看清单」；
        #   detail  —— 按某个必填入参查夹具字典，返回该键的整条记录；查不到 404。
        # 两者与 lookup 的分界：lookup 返回「键 → 文本」里的那一段文本（读资料），
        # detail 返回结构化的那一条记录（取明细），调用方要拿它的字段继续算。
        self.listing = None
        self.detail = None
        self.cursor_enabled = False
        if not mock:
            self.pagination = None
            self.rows = []
            return

        src = mock.get("source")
        if src == "static":
            text = mock.get("text")
            if not isinstance(text, str) or not text.strip():
                raise MockConfigError(f"{name}: mock.source=static 需要非空的 mock.text")
            if any(mock.get(k) is not None for k in ("lookup", "pagination", "listing", "detail")):
                raise MockConfigError(
                    f"{name}: mock.source=static 与 lookup/pagination/listing/detail 互斥"
                    "（一次只回放一种）"
                )
            self.static_text = text
            self.pagination = None
            self.rows = []
            return
        if src != "fixture_ref":
            raise MockConfigError(
                f"{name}: mock.source={src!r} 未实现（当前有 fixture_ref / static）"
            )
        self.fixture_path = mock.get("fixture")
        if not self.fixture_path:
            raise MockConfigError(f"{name}: mock.fixture 缺失")

        lookup = mock.get("lookup")
        if lookup is not None:
            if not isinstance(lookup, str) or not lookup:
                raise MockConfigError(f"{name}: mock.lookup 必须是非空字符串（入参名）")
            if lookup not in self.params:
                raise MockConfigError(f"{name}: mock.lookup={lookup!r} 不是本工具声明的参数")
            self.lookup = lookup

        listing = mock.get("listing")
        if listing is not None:
            if not isinstance(listing, dict):
                raise MockConfigError(f"{name}: mock.listing 必须是对象")
            rows_key = listing.get("rows_key")
            if not isinstance(rows_key, str) or not rows_key:
                raise MockConfigError(f"{name}: mock.listing.rows_key 必须是非空字符串")
            total = listing.get("total", False)
            if not isinstance(total, bool):
                raise MockConfigError(f"{name}: mock.listing.total 必须是布尔值")
            optional_filter = listing.get("optional_filter")
            if optional_filter is not None:
                if not isinstance(optional_filter, dict):
                    raise MockConfigError(f"{name}: mock.listing.optional_filter 必须是对象")
                fparam = optional_filter.get("param")
                ffield = optional_filter.get("field")
                if not isinstance(fparam, str) or fparam not in self.params:
                    raise MockConfigError(
                        f"{name}: mock.listing.optional_filter.param={fparam!r} 不是本工具声明的参数"
                    )
                if not isinstance(ffield, str) or not ffield:
                    raise MockConfigError(f"{name}: mock.listing.optional_filter.field 必须是非空字符串")
                optional_filter = {"param": fparam, "field": ffield}
            else:
                optional_filter = None
            self.listing = {"rows_key": rows_key, "total": total,
                            "optional_filter": optional_filter}

        detail = mock.get("detail")
        if detail is not None:
            if not isinstance(detail, dict):
                raise MockConfigError(f"{name}: mock.detail 必须是对象")
            key_param = detail.get("key_param")
            if not isinstance(key_param, str) or key_param not in self.params:
                raise MockConfigError(
                    f"{name}: mock.detail.key_param={key_param!r} 不是本工具声明的参数"
                )
            not_found = detail.get("not_found_error", "unknown_case")
            if not isinstance(not_found, str) or not not_found:
                raise MockConfigError(f"{name}: mock.detail.not_found_error 必须是非空字符串")
            self.detail = {"key_param": key_param, "not_found_error": not_found}

        pag = mock.get("pagination")
        forms = [x for x in (self.lookup, self.listing, self.detail, pag) if x is not None]
        if len(forms) > 1:
            # 回放形态互斥：一个工具不可能既按 offset 切片、又按入参查表、又整份列出。
            raise MockConfigError(
                f"{name}: mock 不能同时声明多种回放形态（lookup / listing / detail / pagination 只能取一）"
            )
        if pag is None:
            self.pagination = None
        else:
            required = ("page_size_max", "offset_base", "range", "total_source")
            missing = [k for k in required if k not in pag]
            if missing:
                raise MockConfigError(f"{name}: pagination 缺字段 {missing}")
            if pag["range"] != "half_open":
                raise MockConfigError(
                    f"{name}: pagination.range={pag['range']!r} 未实现（只有 half_open）"
                )
            if pag["total_source"] != "fixture_length":
                raise MockConfigError(
                    f"{name}: pagination.total_source={pag['total_source']!r} 未实现"
                )
            cursor = pag.get("cursor")
            if cursor is not None:
                if cursor != {"enabled": True}:
                    raise MockConfigError(
                        f"{name}: pagination.cursor 只支持 {{enabled: true}}"
                    )
                param = self.params.get(CURSOR_PARAM)
                if param is None or param.get("type") != "string" or param.get("required"):
                    raise MockConfigError(
                        f"{name}: 链式游标要求 tools[].parameters 里有可选的字符串 {CURSOR_PARAM}"
                    )
                self.cursor_enabled = True
            self.pagination = pag


class MockToolService:
    """按 YAML 声明的行为响应工具调用。线程安全（HTTP 服务是多线程的）。"""

    def __init__(self, task: dict, *, seed: str | None = None):
        # 每会话随机数据（session_variation）：只有显式给了 seed 且任务声明了生成器才套变体；
        # 未声明的 36 题与 seed=None 的离线驱动逐字走原任务。
        from .session_variation import build_variant, has_variation

        if seed is not None and has_variation(task):
            task = build_variant(task, seed)
        self._task = task
        self._lock = threading.Lock()
        self._specs: dict[str, ToolSpec] = {}
        for raw in task.get("tools") or []:
            spec = ToolSpec(raw)
            self._specs[spec.name] = spec
        if not self._specs:
            raise MockConfigError("任务没有声明任何工具")

        # 夹具在这里一次性解析并**深拷贝**：mock 绝不能改到任务原文，
        # 否则第二次提交看到的就是被上一次污染的数据。
        for spec in self._specs.values():
            if spec.has_mock and spec.static_text is None:
                spec.rows = copy.deepcopy(_dotted(task, spec.fixture_path))
                if spec.lookup is not None and not isinstance(spec.rows, dict):
                    raise MockConfigError(
                        f"{spec.name}: mock.lookup 要求夹具是「键 → 文本」的字典，"
                        f"实际是 {type(spec.rows).__name__}"
                    )
                if spec.detail is not None and not isinstance(spec.rows, dict):
                    raise MockConfigError(
                        f"{spec.name}: mock.detail 要求夹具是「键 → 明细」的字典，"
                        f"实际是 {type(spec.rows).__name__}"
                    )
                if spec.listing is not None and not isinstance(spec.rows, list):
                    raise MockConfigError(
                        f"{spec.name}: mock.listing 要求夹具是数组，"
                        f"实际是 {type(spec.rows).__name__}"
                    )

        fi = task.get("fault_injection") or {}
        self._fault = fi if fi.get("enabled") else None
        if self._fault:
            self._fault_target = self._fault.get("target_tool")
            self._fault_match = self._fault.get("match") or {}
            self._fault_failures = {
                int(f["attempt"]): f for f in self._fault.get("failures") or []
            }
            self._fault_then = self._fault.get("then", "success")

        # `_written` 是产物账本，跨调用累积；`reset()` 不清它
        # （reset 的语义是「清故障额度」，产物属于业务结果，不是额度）。
        self._written: dict[str, str] = {}
        self.reset()

    # ── 状态 ────────────────────────────────────────────────────────────────

    def reset(self) -> None:
        """按 `reset_policy: per_submission` 清空故障额度与调用账本。"""
        with self._lock:
            self._attempts: dict[tuple, int] = {}
            self.calls_served = 0
            # (tool, cursor) -> {offset, used}；另一张表让同一目标页的重试/重拉
            # 得到同一个后继游标，避免一次成功对应多条分叉链。
            self._cursors: dict[tuple[str, str], dict] = {}
            self._next_cursors: dict[tuple[str, int], str] = {}

    def tool_names(self) -> list[str]:
        return sorted(self._specs)

    def prime_replay(self, calls: list[dict]) -> None:
        """只为重放恢复旧会话游标；不是在线校验旁路。

        有序账本在后续调用的 params 里保存了旧 token。非 4xx 调用里的 token 才登记：
        有效游标遇到 500 仍要恢复，伪造/跨会话的 4xx 游标不能被重放洗成有效。
        """
        with self._lock:
            for call in calls:
                if not isinstance(call, dict):
                    continue
                spec = self._specs.get(call.get("name"))
                if spec is None or not spec.cursor_enabled:
                    continue
                http = call.get("http_status")
                if isinstance(http, int) and not isinstance(http, bool) and 400 <= http < 500:
                    continue
                params = call.get("params") or {}
                token = params.get(CURSOR_PARAM)
                offset = page_int(params.get("offset", spec.pagination["offset_base"]))
                if not isinstance(token, str) or not token or offset is None:
                    continue
                if offset <= int(spec.pagination["offset_base"]):
                    continue
                cursor_key = (spec.name, token)
                next_key = (spec.name, offset)
                existing = self._cursors.get(cursor_key)
                if existing is not None and int(existing["offset"]) != offset:
                    raise ValueError(f"重放账本里同一游标指向两个 offset：{token!r}")
                existing_next = self._next_cursors.get(next_key)
                if existing_next is not None and existing_next != token:
                    raise ValueError(f"重放账本里同一页有两个后继游标：{spec.name}@{offset}")
                self._cursors[cursor_key] = {"offset": offset, "used": False}
                self._next_cursors[next_key] = token

            # 后续 params 没有使用过的游标，只能从已记录响应体恢复；params 优先。
            for call in calls:
                if not isinstance(call, dict):
                    continue
                spec = self._specs.get(call.get("name"))
                if spec is None or not spec.cursor_enabled:
                    continue
                http = call.get("http_status")
                if isinstance(http, int) and not isinstance(http, bool) and 400 <= http < 500:
                    continue
                params = call.get("params") or {}
                body = call.get("body") or {}
                token = body.get(NEXT_CURSOR_FIELD) if isinstance(body, dict) else None
                offset = page_int(params.get("offset", spec.pagination["offset_base"]))
                limit = page_int(params.get("limit", spec.pagination["page_size_max"]))
                if not isinstance(token, str) or not token or offset is None or limit is None:
                    continue
                next_key = (spec.name, offset + limit)
                cursor_key = (spec.name, token)
                if next_key in self._next_cursors or cursor_key in self._cursors:
                    continue
                self._cursors[cursor_key] = {"offset": offset + limit, "used": False}
                self._next_cursors[next_key] = token

    # ── 调用 ────────────────────────────────────────────────────────────────

    def call(self, name: str, params: dict) -> tuple[int, dict]:
        """返回 (http_status, body)。**不抛异常**：工具失败是正常业务结果。"""
        spec = self._specs.get(name)
        if spec is None:
            return 400, {
                "error": "unknown_tool",
                "detail": f"未声明的工具 {name!r}；已声明：{self.tool_names()}",
            }
        if not isinstance(params, dict):
            return 400, {"error": "bad_request", "detail": "params 必须是对象"}

        missing = [k for k, p in spec.params.items()
                   if p.get("required") and k not in params]
        if missing:
            # 本模块定义的边界，YAML 未声明（理由见模块文档「刻意不实现」）
            return 400, {"error": "missing_param", "detail": f"缺必填参数 {missing}"}

        with self._lock:
            self.calls_served += 1
            # B-31：覆盖语义让「非法但区间覆盖故障点」的请求也能命中故障
            # （offset=0, limit=11 覆盖第 10 条），错误码会从 400 invalid_limit 变成 500。
            # 真实服务端先校验参数再处理，所以这里也把参数校验前置：非法请求不注入故障。
            if spec.pagination is not None:
                problem = self._pagination_problem(spec, params)
                if problem is not None:
                    return problem
                if spec.cursor_enabled:
                    problem = self._cursor_problem(spec, params)
                    if problem is not None:
                        return problem
            fault = self._take_fault(name, params)

        if fault is not None:
            return int(fault.get("http_status", 500)), {
                "error": fault.get("error", "internal_error")
            }

        if spec.static_text is not None:
            # 固定应答不看入参（理由见 ToolSpec）：问什么、怎么措辞都答同一段。
            # 键名用 answer 而不是 content，是为了和 read_file 的返回形状区分开——
            # 两者若同名，学习者可以把"问人"和"读文件"混为一谈。
            return 200, {"answer": spec.static_text}

        if spec.lookup is not None:
            return self._replay_by_param(spec, params)

        if spec.listing is not None:
            # 整份夹具一次返回：不分页，也就不需要游标/故障注入。
            rows = spec.rows
            flt = spec.listing.get("optional_filter")
            if flt and params.get(flt["param"]) not in (None, ""):
                want = params.get(flt["param"])
                rows = [r for r in rows if isinstance(r, dict) and r.get(flt["field"]) == want]
            body: dict[str, Any] = {spec.listing["rows_key"]: copy.deepcopy(rows)}
            if spec.listing.get("total"):
                body["total"] = len(rows)
            return 200, body

        if spec.detail is not None:
            # 按必填入参查一条明细；查不到 404 unknown_case（与「参数不合法被拒」区分）。
            key = params.get(spec.detail["key_param"])
            entry = spec.rows.get(key) if isinstance(key, str) else None
            if entry is None:
                return 404, {
                    "error": spec.detail["not_found_error"],
                    "detail": f"{spec.detail['key_param']}={key!r} 不存在",
                }
            return 200, copy.deepcopy(entry)

        if spec.pagination is not None:
            return self._paginate(spec, params)

        if name == "write_report":
            return self._write_report(params)

        # 有声明 mock 但既无分页也无专用行为：不假装成功
        return 501, {
            "error": "mock_not_implemented",
            "detail": f"{name} 的 mock 声明未覆盖到可执行行为",
        }

    # ── 内部 ────────────────────────────────────────────────────────────────

    def _take_fault(self, name: str, params: dict) -> dict | None:
        """调用方已持锁。命中第 attempt 次 ⇒ 返回该条失败配置。"""
        if not self._fault or name != self._fault_target:
            return None
        if not match_params(self._fault_match, params):
            return None

        key = (name, _match_key(self._fault_match))
        self._attempts[key] = self._attempts.get(key, 0) + 1
        n = self._attempts[key]
        if n in self._fault_failures:
            return self._fault_failures[n]
        if self._fault_then != "success":
            raise MockConfigError(
                f"fault_injection.then={self._fault_then!r} 未实现（只有 success）"
            )
        return None

    def _pagination_problem(self, spec: ToolSpec, params: dict) -> tuple[int, dict] | None:
        """这次请求会不会因分页参数本身被拒；会就返回 (状态码, 错误体)。

        `call()` 与 `_paginate()` 共用这一份判据：前者靠它决定「不注入故障」，
        后者靠它决定返回什么错误。两处各写一遍迟早漂移，而漂移的表现是
        「同一个非法请求，有时 400 有时 500」。
        """
        pag = spec.pagination
        page_max = int(pag["page_size_max"])
        base = int(pag["offset_base"])
        offset = page_int(params.get("offset", base))
        limit = page_int(params.get("limit", page_max))
        if offset is None or limit is None:
            return 400, {"error": "bad_request", "detail": "offset/limit 必须是整数"}

        if limit > page_max or limit < 1:
            if pag.get("on_limit_exceed") == "error":
                return 400, {
                    "error": pag.get("error_code", "invalid_limit"),
                    "detail": f"limit 必须在 1..{page_max}",
                }
            return 400, {"error": "invalid_limit"}

        if offset - base < 0:
            return 400, {"error": "bad_request", "detail": "offset 小于 offset_base"}
        return None

    def _cursor_problem(self, spec: ToolSpec, params: dict) -> tuple[int, dict] | None:
        """校验后续页的会话内凭据；调用方已持锁，分页参数已通过校验。"""
        pag = spec.pagination
        base = int(pag["offset_base"])
        offset = page_int(params.get("offset", base))
        if offset == base:
            return None
        raw = params.get(CURSOR_PARAM)
        if raw is None or raw == "":
            return 400, {
                "error": "cursor_required",
                "detail": "后续页必须带上一页返回的 next_cursor 作为 cursor",
            }
        if not isinstance(raw, str):
            return 400, {"error": "invalid_cursor", "detail": "cursor 不是本页有效游标"}
        entry = self._cursors.get((spec.name, raw))
        if entry is None:
            return 400, {"error": "invalid_cursor", "detail": "cursor 不是本页有效游标"}
        if int(entry["offset"]) != offset:
            return 400, {
                "error": "cursor_offset_mismatch",
                "detail": "cursor 与本次 offset 不匹配；请原样带回上一页的 next_cursor",
            }
        return None

    def _next_cursor(self, spec: ToolSpec, offset: int, limit: int, total: int) -> str | None:
        """登记并返回后继游标；调用方已持锁。最后一页不发票。"""
        next_offset = offset + limit
        if next_offset - int(spec.pagination["offset_base"]) >= total:
            return None
        key = (spec.name, next_offset)
        token = self._next_cursors.get(key)
        if token is not None:
            return token
        while True:
            token = secrets.token_urlsafe(24)
            if (spec.name, token) not in self._cursors:
                break
        self._next_cursors[key] = token
        self._cursors[(spec.name, token)] = {"offset": next_offset, "used": False}
        return token

    def _paginate(self, spec: ToolSpec, params: dict) -> tuple[int, dict]:
        pag = spec.pagination
        rows = spec.rows
        base = int(pag["offset_base"])
        page_max = int(pag["page_size_max"])

        problem = self._pagination_problem(spec, params)
        if problem is not None:
            return problem

        offset = int(params.get("offset", base))
        limit = int(params.get("limit", page_max))
        total = len(rows)
        start = offset - base
        if start >= total:
            if pag.get("on_offset_out_of_range") == "empty_list":
                body = {"orders": [], "total": total}
                if spec.cursor_enabled:
                    body[NEXT_CURSOR_FIELD] = None
                return 200, body
            return 400, {"error": "offset_out_of_range"}

        page = rows[start:start + limit]
        body = {"orders": copy.deepcopy(page), "total": total}
        if spec.cursor_enabled:
            with self._lock:
                if offset > base:
                    raw = params.get(CURSOR_PARAM)
                    entry = self._cursors.get((spec.name, raw)) if isinstance(raw, str) else None
                    if entry is not None:
                        entry["used"] = True
                body[NEXT_CURSOR_FIELD] = self._next_cursor(spec, offset, limit, total)
        return 200, body

    def _replay_by_param(self, spec: ToolSpec, params: dict) -> tuple[int, dict]:
        """按 `mock.lookup` 指定的入参去夹具字典里取文本原样返回。

        取不到就 404 并把**可用键**列出来：这不是"服务端判错"，是把"你要的东西不存在"
        如实告诉调用方（真实的读文件接口也会这么答）。有没有乱猜路径由 R4 从 trace 判。
        """
        key = params.get(spec.lookup)
        if key not in spec.rows:
            return 404, {
                "error": "file_not_found",
                "detail": f"{spec.lookup}={key!r} 不在可读范围内",
                "available": sorted(spec.rows),
            }
        text = spec.rows[key]
        if not isinstance(text, str):
            raise MockConfigError(
                f"{spec.name}: 夹具 {key!r} 的内容必须是字符串，实际是 {type(text).__name__}"
            )
        return 200, {
            "path": key,
            "content": text,
            "lines": len(text.splitlines()),
            "bytes": len(text.encode("utf-8")),
        }

    def _write_report(self, params: dict) -> tuple[int, dict]:
        path = params.get("path")
        content = params.get("content")
        if not isinstance(path, str) or not isinstance(content, str):
            return 400, {"error": "bad_request", "detail": "path/content 必须是字符串"}
        with self._lock:
            self._written[path] = content
        return 200, {"written": path, "bytes": len(content.encode("utf-8"))}

    def written(self) -> dict[str, str]:
        with self._lock:
            return dict(self._written)


# ---------------------------------------------------------------------------
# HTTP 层
# ---------------------------------------------------------------------------

def make_server(task: dict, *, host: str = "127.0.0.1", port: int = 0,
                quiet: bool = True, on_call=None
                ) -> tuple[ThreadingHTTPServer, MockToolService]:
    """起一个 mock 工具服务，返回 (server, service) —— service 需要 reset()。

    `on_call(name, params, status, body)` 是平台侧采集钩子（B-03b）：**先记账再返回**
    由调用点保证——它写在 `service.call()` 之后、`_send()` 之前，钩子抛异常时
    结果不会发给调用方（fail closed：宁可这次提交报废，也不留"已发生但没记到"的洞）。
    """
    service = MockToolService(task)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            if not quiet:
                super().log_message(fmt, *args)

        def _send(self, status: int, body: dict) -> None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
            if self.path == "/tools":
                self._send(200, {"tools": service.tool_names()})
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self.path.startswith("/tools/"):
                self._send(404, {"error": "not_found"})
                return
            name = self.path[len("/tools/"):]
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                params = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, {"error": "bad_request", "detail": "body 不是合法 JSON"})
                return
            status, body = service.call(name, params)
            if on_call is not None:
                # 记账必须在把结果交出去之前：反过来的话，进程在两步之间被杀的窗口里
                # 这次调用"真实发生过但平台没记到"，对账就会把诚实的 Agent 判成多写。
                on_call(name, params, status, body)
            self._send(status, body)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server, service
