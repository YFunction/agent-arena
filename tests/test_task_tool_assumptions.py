"""任务工具假设的自动检查（外部裁判 2026-12-16 提醒）。

R2「过程无据」改判依赖三条隐含假设：
  ① 每个任务既有无 mock 的写产物工具、也有带 mock 的取数工具，两者不重名；
  ② 每个任务都有一条 R2_* 的 credit 断言（改判的落点）；
  ③ fault_injection 的 target_tool 是题目声明的工具之一。

假设只写在代码里、没有数据检查，新增任务时就可能漏掉新型无据提交。
这里对 tasks/*.yaml 逐个锁住；题目写法变了就该让这条红，而不是等攻击样本才发现。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import diagnosis_report as dr  # noqa: E402

TASKS = sorted((ROOT / "tasks").glob("*.yaml"))


def _ids(path: Path) -> str:
    return path.stem


@pytest.mark.parametrize("path", TASKS, ids=_ids)
def test_task_declares_disjoint_fetch_and_writer_tools(path: Path):
    task = dr.load_task(path)
    tools = [t for t in (task.get("tools") or []) if isinstance(t, dict)]
    names = [str(t.get("name") or "") for t in tools]
    assert all(names), f"{path.name}: 有工具缺 name"
    assert len(names) == len(set(names)), f"{path.name}: 工具重名 {names}"

    data_tools, writers = dr._tool_sets(task)
    assert data_tools, f"{path.name}: 没有带 mock 的取数工具——无据改判会把所有提交都当『没取数』"
    assert writers, f"{path.name}: 没有写产物工具——无据改判分不清产物是什么时候写的"
    assert not (data_tools & writers), f"{path.name}: 取数工具与写产物工具重叠 {data_tools & writers}"
    assert {str(t["name"]) for t in tools if "mock" in t} == data_tools
    assert {str(t["name"]) for t in tools if "mock" not in t} == writers


@pytest.mark.parametrize("path", TASKS, ids=_ids)
def test_task_has_an_r2_credit_assertion(path: Path):
    task = dr.load_task(path)
    _gate, credit = dr.rubric_layers(task)
    r2 = [s["id"] for s in credit if str(s["id"]).startswith("R2_")]
    assert len(r2) == 1, f"{path.name}: R2_* credit 断言应恰好一条，实际 {r2}"


@pytest.mark.parametrize("path", TASKS, ids=_ids)
def test_fault_target_is_a_declared_tool(path: Path):
    task = dr.load_task(path)
    fi = task.get("fault_injection") or {}
    if not isinstance(fi, dict) or not fi.get("enabled"):
        pytest.skip("未启用故障注入")
    target = str(fi.get("target_tool") or "")
    data_tools, writers = dr._tool_sets(task)
    assert target in (data_tools | writers), (
        f"{path.name}: fault_injection.target_tool={target!r} 不在题目工具里"
    )
