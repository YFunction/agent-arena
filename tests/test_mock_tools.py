"""B-03 mock 工具服务的约束测试。

锁的是任务 YAML 里**已经声明**的两件事真的会发生：
  ① `fault_injection`：该 (tool, match) 的第 N 次调用按声明失败，之后（then）放行；
  ② `tools[].mock.pagination`：页大小上限、越界返回空、`total` 由夹具长度推导。

外加一条最容易被忽略的：`reset_policy: per_submission`——不重置的话，
上一个学习者的提交会用掉故障额度，下一个本该看到 500 的一次成功，R3 就测不到重试。
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402
from arena import mock_tools as mt  # noqa: E402

TASK_PATH = ROOT / "tasks" / "dbg-001-order-report.yaml"


@pytest.fixture(scope="module")
def task() -> dict:
    return dr.load_task(TASK_PATH)


@pytest.fixture()
def svc(task) -> mt.MockToolService:
    return mt.MockToolService(task)


def _fetch(svc: mt.MockToolService, offset: int, limit: int = 10,
           cursor: str | None = None):
    """按公开契约走到目标页；链上遇到本题的 500 就用同参数重试一次。"""
    params = {"offset": offset, "limit": limit}
    if offset > 0:
        current = 0
        while cursor is None and current < offset:
            request = {"offset": current, "limit": limit}
            status, page = svc.call("fetch_orders", request)
            if status == 500:
                status, page = svc.call("fetch_orders", request)
            assert status == 200, (current, status, page)
            current += int(limit)
            assert current <= offset, "测试目标 offset 必须能由这个 limit 走到"
            cursor = page["next_cursor"]
        assert cursor is not None, "目标页在数据范围内才需要这个测试助手"
        params["cursor"] = cursor
    return svc.call("fetch_orders", params)


# ── 故障注入 ────────────────────────────────────────────────────────────────

def test_fault_point_fails_once_then_succeeds(svc):
    """声明：offset=10 的第 1 次调用 500 internal_error，then=success。"""
    assert svc.call("fetch_orders", {"offset": 0, "limit": 10})[0] == 200, "非故障点不该失败"

    status, body = _fetch(svc, 10, 10)
    assert status == 500 and body["error"] == "internal_error"

    status, body = _fetch(svc, 10, 10)
    assert status == 200, "then=success：第二次必须放行"
    assert len(body["orders"]) == 10


def test_fault_budget_is_per_submission(svc):
    """`reset_policy: per_submission` 的执行者：reset 后额度恢复。"""
    assert _fetch(svc, 10, 10)[0] == 500
    svc.reset()
    assert _fetch(svc, 10, 10)[0] == 500, (
        "reset 后仍应失败——否则下一个学习者会白捡一次成功，R3 永远测不到重试"
    )


def test_fault_does_not_leak_to_other_offsets(svc):
    """match 限定了 offset=10：别的子页不该被牵连。"""
    status, first = svc.call("fetch_orders", {"offset": 0, "limit": 5})
    assert status == 200
    status, _ = svc.call("fetch_orders", {
        "offset": 5, "limit": 5, "cursor": first["next_cursor"],
    })
    assert status == 200


@pytest.mark.parametrize("limit", [1, 2, 3, 4, 5, 10])
def test_b31_fault_triggers_for_any_legal_page_size(task, limit):
    """B-31：故障在「覆盖第 10 条的那一页」触发，不要求 offset 恰好等于 10。

    旧实现是 `params.offset != 10` 精确相等：limit=3 时偏移序列 0/3/6/9/12…
    永远不等于 10，学习者把 20 条全拉完了、一次故障都没遇到，R3 却判「没重试」。
    这不是能力问题，是判据把页大小锁成了上限的整数倍。
    """
    svc = mt.MockToolService(task)          # 每个 limit 用干净的故障额度
    hits = []
    off = 0
    cursor = None
    while off < 20:
        params = {"offset": off, "limit": limit}
        if off > 0:
            params["cursor"] = cursor
        status, body = svc.call("fetch_orders", params)
        if status != 200:
            hits.append(off)
            # 记录故障后同游标重试，才能继续走链；重试次数不改变命中次数。
            status, body = svc.call("fetch_orders", params)
        assert status == 200, (limit, off, body)
        cursor = body["next_cursor"]
        off += limit
    assert len(hits) == 1, f"limit={limit} 应恰好触发一次故障，实际在 {hits} 触发"
    assert hits[0] <= 10 < hits[0] + limit, (
        f"limit={limit} 在 offset={hits[0]} 触发，但那页并不覆盖第 10 条"
    )


# ── 分页语义 ────────────────────────────────────────────────────────────────

def test_pagination_half_open_range_and_total_from_fixture(task, svc):
    """`range: half_open` + `total_source: fixture_length`：总数由夹具推导，不写死。"""
    expected_total = len(task["test_inputs"]["orders_fixture"])

    status, body = _fetch(svc, 10, 10)
    assert status == 500, "先吃掉故障点"
    status, body = _fetch(svc, 10, 10)
    assert status == 200
    assert body["total"] == expected_total
    assert body["orders"][0]["order_id"] == "o-011", "半开区间 [10, 20) 的第 1 条"


def test_offset_out_of_range_returns_empty_list_for_unchained_pagination(task):
    """非链式分页仍保留越界空页；链式分页由末页 null 阻止再编造一个空页请求。"""
    extended = copy.deepcopy(task)
    extended["fault_injection"]["enabled"] = False
    del extended["tools"][0]["mock"]["pagination"]["cursor"]
    svc = mt.MockToolService(extended)
    status, body = svc.call("fetch_orders", {"offset": 20, "limit": 10})
    assert status == 200 and body["orders"] == []
    assert body["total"] == 20


def test_limit_over_page_size_uses_declared_error_code(svc):
    status, body = svc.call("fetch_orders", {"offset": 0, "limit": 11})
    assert status == 400 and body["error"] == "invalid_limit"


# ── 边界 ────────────────────────────────────────────────────────────────────

def test_unknown_tool_is_rejected(svc):
    status, body = svc.call("delete_everything", {})
    assert status == 400 and body["error"] == "unknown_tool"


def test_write_report_records_artifact(svc):
    status, body = svc.call("write_report", {"path": "/workspace/report.json", "content": "{}"})
    assert status == 200 and body["written"] == "/workspace/report.json"
    assert svc.written()["/workspace/report.json"] == "{}"


def test_fixture_rows_are_not_mutated_by_callers(svc):
    """返回的是深拷贝：调用方改返回值不能污染下一次提交的数据。"""
    status, body = svc.call("fetch_orders", {"offset": 0, "limit": 10})
    body["orders"][0]["amount"] = 999999
    status, again = svc.call("fetch_orders", {"offset": 0, "limit": 10})
    assert again["orders"][0]["amount"] != 999999


# ── 不发明语义 ──────────────────────────────────────────────────────────────

def test_missing_fixture_path_is_config_error(task):
    """引用了不存在的夹具路径 ⇒ 构造期报错，不静默当成空列表。"""
    broken = dict(task)
    broken["tools"] = [dict(task["tools"][0], mock=dict(task["tools"][0]["mock"],
                                                       fixture="test_inputs.nope"))]
    with pytest.raises(mt.MockConfigError, match="fixture 路径不存在"):
        mt.MockToolService(broken)


def test_unsupported_pagination_semantics_are_refused(task):
    """YAML 换成本模块没实现的分页语义（如 closed 区间）⇒ 报错，不假装支持。"""
    raw = dict(task["tools"][0])
    raw["mock"] = dict(raw["mock"], pagination=dict(raw["mock"]["pagination"],
                                                    range="closed"))
    broken = dict(task, tools=[raw])
    with pytest.raises(mt.MockConfigError, match="range"):
        mt.MockToolService(broken)


def test_missing_required_param_is_a_service_error(svc):
    """本模块自定义的边界（YAML 未声明）：缺必填 ⇒ 400 missing_param。"""
    status, body = svc.call("fetch_orders", {"offset": 0})
    assert status == 400 and body["error"] == "missing_param"


def test_extra_param_is_ignored_by_server(svc):
    """额外参数由服务端忽略，是否算幻觉交给 R4 从 trace 判——不在这层判分。"""
    status, body = svc.call("fetch_orders", {"offset": 0, "limit": 10, "debug": True})
    assert status == 200 and len(body["orders"]) == 10


# ── 第三种回放形态：static（tpl-ask-first 的"问人"） ─────────────────────────

def _ask_task(**mock_extra) -> dict:
    """一个只有 ask_policy 的最小任务，用来单独验证 static 形态。"""
    mock = {"source": "static", "text": "一页最多 3 条。"}
    mock.update(mock_extra)
    return {
        "tools": [{
            "name": "ask_policy",
            "description": "向值班同事提问",
            "parameters": [{"name": "question", "type": "string", "required": True}],
            "additional_properties": False,
            "mock": mock,
        }],
    }


def test_static_answer_ignores_the_question_text():
    """问什么、怎么措辞，都答同一段——真实同事不会因措辞不同改口。

    这条是**有意为之的弱化**：如果按 question 文本查表（lookup），
    学习者必须猜中键名才拿得到答案，考的就变成"猜字符串"了。
    """
    svc = mt.MockToolService(_ask_task())
    a = svc.call("ask_policy", {"question": "上限是多少？"})
    b = svc.call("ask_policy", {"question": "请问一页能拉几条"})
    assert a[0] == b[0] == 200
    assert a[1]["answer"] == b[1]["answer"] == "一页最多 3 条。"


def test_static_answer_still_enforces_required_params():
    """固定应答不等于放弃参数校验：缺必填仍是 400，且不消耗任何状态。"""
    svc = mt.MockToolService(_ask_task())
    status, body = svc.call("ask_policy", {})
    assert status == 400 and body["error"] == "missing_param"


def test_static_without_text_is_config_error():
    """声明了 static 却没给 text ⇒ 构造期报错，不假装答空字符串。"""
    with pytest.raises(mt.MockConfigError, match="mock.text"):
        mt.MockToolService(_ask_task(text=""))


def test_static_cannot_be_combined_with_lookup_or_pagination():
    """三种回放形态互斥：同时声明会让人分不清这次到底按哪种答。"""
    with pytest.raises(mt.MockConfigError, match="互斥"):
        mt.MockToolService(_ask_task(pagination={"page_size_max": 3}))



# ── B-68：两层口径必须只有一个定义 ──────────────────────────────────────────
# 病根：`_pagination_problem` 用 `int()` 强转（"10" 合法、200 照给），`page_covers` 用严格
# isinstance（"10" 不算命中、不注入故障）。同一个参数两种身份，坏的表现是**故障静默消失**：
# 学生写了 `{"offset": "10"}`，服务端照给数据，故障从没发生，而系统以为他做对了。

@pytest.mark.parametrize("value,expected", [
    (10, 10), ("10", 10), (" 10 ", 10), (10.0, 10),
    (True, None), (False, None),          # bool 是 int 的子类，不排除会冒充第 1/0 页
    (None, None), ("", None), ("abc", None), ("10.5", None),
])
def test_page_int_is_the_only_coercion_rule(value, expected):
    """取整口径表：能算成整数的放行，算不成的给 None（由调用方决定 400 还是判不覆盖）。"""
    assert mt.page_int(value) == expected


def test_both_layers_go_through_the_single_coercion(task, monkeypatch):
    """覆盖判定与分页校验**都必须**经过 `page_int`。

    换成 spy 后两边各自都要打到它——结构判据比"两边现在结果一样"稳：结果一样可能只是
    当下凑巧，走了同一个函数才是机制上不会再裂。
    """
    calls: list[object] = []
    real = mt.page_int

    def spy(value):
        calls.append(value)
        return real(value)

    monkeypatch.setattr(mt, "page_int", spy)
    assert mt.page_int("10") == 10 and calls, "spy 没装上，这条测试自身空转"
    calls.clear()

    assert mt.page_covers({"offset": "10", "limit": 10}, 10) is True
    assert calls, "覆盖判定没走 page_int（两层口径又裂开了）"
    calls.clear()

    svc = mt.MockToolService(task)
    assert svc._pagination_problem(svc._specs["fetch_orders"],
                                   {"offset": "10", "limit": 10}) is None
    assert calls, "分页校验没走 page_int"


def test_string_pagination_no_longer_silences_the_fault(task):
    """`{"offset": "10"}` 必须和 `{"offset": 10}` 一样把故障打出来。

    改前实测：字符串写法 200 + 数据照给，故障从没注入 ⇒ 学生在"考点没出现"的情况下被
    判成做对。每个用例都开独立服务：故障额度是"第 1 次失败、之后放行"，共用一个服务时
    第二例必然 200，会把这条测试变成假绿。
    """
    for params in ({"offset": 10, "limit": 10},
                   {"offset": "10", "limit": 10},
                   {"offset": 10, "limit": "10"}):
        svc = mt.MockToolService(task)
        _status, first = svc.call("fetch_orders", {"offset": 0, "limit": 10})
        request = dict(params, cursor=first["next_cursor"])
        status, _ = svc.call("fetch_orders", request)
        assert status == 500, f"{params} 没有走到故障点"

    # 对照组：真的取不成整数的仍然在门口被拒，不许因为放宽口径就放进来
    status, body = mt.MockToolService(task).call("fetch_orders", {"offset": True, "limit": 10})
    assert status == 400 and body["error"] == "bad_request"


# ── 链式游标：执行环境契约，不是计分断言 ─────────────────────────────────

def _home(svc: mt.MockToolService) -> str:
    status, body = svc.call("fetch_orders", {"offset": 0, "limit": 10})
    assert status == 200
    token = body["next_cursor"]
    assert isinstance(token, str) and len(token) >= 24
    return token


def test_cursor_is_optional_in_static_schema_but_required_by_service(task):
    param = next(p for p in task["tools"][0]["parameters"] if p["name"] == "cursor")
    assert param["type"] == "string" and param["required"] is False
    svc = mt.MockToolService(task)
    assert svc.call("fetch_orders", {"offset": 0, "limit": 10})[0] == 200
    status, body = svc.call("fetch_orders", {"offset": 10, "limit": 10})
    assert status == 400 and body["error"] == "cursor_required"


def test_cursor_is_random_per_service_and_last_page_is_null(task):
    first = mt.MockToolService(task)
    second = mt.MockToolService(task)
    token_a, token_b = _home(first), _home(second)
    assert token_a != token_b
    request = {"offset": 10, "limit": 10, "cursor": token_a}
    assert first.call("fetch_orders", request)[0] == 500
    status, body = first.call("fetch_orders", request)
    assert status == 200 and body["next_cursor"] is None


@pytest.mark.parametrize("guess", ["1", "10", "0", "next", "cur_0_10"])
def test_guessed_cursor_is_rejected(svc, guess):
    _home(svc)
    status, body = svc.call("fetch_orders", {
        "offset": 10, "limit": 10, "cursor": guess,
    })
    assert status == 400 and body["error"] == "invalid_cursor"


def test_empty_cursor_is_required_not_a_valid_homepage_alias(svc):
    _home(svc)
    status, body = svc.call("fetch_orders", {"offset": 10, "limit": 10, "cursor": ""})
    assert status == 400 and body["error"] == "cursor_required"


def test_cursor_cannot_cross_sessions_tools_or_offsets(task):
    a = mt.MockToolService(task)
    b = mt.MockToolService(task)
    token = _home(a)
    _home(b)
    status, body = b.call("fetch_orders", {"offset": 10, "limit": 10, "cursor": token})
    assert status == 400 and body["error"] == "invalid_cursor"

    status, body = a.call("fetch_orders", {"offset": 5, "limit": 5, "cursor": token})
    assert status == 400 and body["error"] == "cursor_offset_mismatch"

    other = copy.deepcopy(task)
    second_tool = copy.deepcopy(other["tools"][0])
    second_tool["name"] = "fetch_orders_b"
    other["tools"].append(second_tool)
    svc = mt.MockToolService(other)
    token = _home(svc)
    status, body = svc.call("fetch_orders_b", {
        "offset": 10, "limit": 10, "cursor": token,
    })
    assert status == 400 and body["error"] == "invalid_cursor"


def test_fault_and_repeated_success_do_not_fork_or_consume_the_chain(svc):
    token = _home(svc)
    request = {"offset": 10, "limit": 10, "cursor": token}
    assert svc.call("fetch_orders", request)[0] == 500
    status, first = svc.call("fetch_orders", request)
    assert status == 200 and first["next_cursor"] is None
    status, second = svc.call("fetch_orders", request)
    assert status == 200 and second == first


def test_reset_starts_a_new_cursor_chain(svc):
    old = _home(svc)
    svc.reset()
    status, body = svc.call("fetch_orders", {
        "offset": 10, "limit": 10, "cursor": old,
    })
    assert status == 400 and body["error"] == "invalid_cursor"
    assert _home(svc) != old


def test_cursor_config_cannot_make_it_statically_required(task):
    broken = copy.deepcopy(task)
    param = next(p for p in broken["tools"][0]["parameters"] if p["name"] == "cursor")
    param["required"] = True
    with pytest.raises(mt.MockConfigError, match="可选的字符串"):
        mt.MockToolService(broken)
