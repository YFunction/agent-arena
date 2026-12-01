"""同一个测试文件里不许有重名的顶层定义（2026-12-01 加，起因见下）。

做 B-61 时顺手看到 `tests/test_report_html.py` 里有 11 个顶层定义各出现两次
（`test_page_carries_training_sheet_and_recall_when_task_is_given`、`_task` 等），
`tests/test_hosting.py` 里还有 1 个。两处内容逐字相同，像是整块被粘贴了两遍（成因未考证）。

Python 的语义是**后一个定义覆盖前一个**，pytest 按模块属性收集，所以前一份永远不执行。
当时两份一致，覆盖率没有损失——但陷阱已经埋好：谁去改**读到的那一份**
（文件里靠前、看起来更该改的那份），测试照样绿，因为跑的是另一份。
这正是本项目一直在防的那类「禁用一段实现照样绿」。

所以这条不靠人眼：ast 扫一遍，重名就红。**判据是可复核的**——
手工版本就是 `grep "^def " tests/*.py | sort | uniq -d`，只是多了"按文件分组"这层。
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _top_level_names(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


def _repeated(path: Path) -> list[str]:
    """该文件里出现不止一次的顶层名字（排序后返回，便于比对）。"""
    return sorted(name for name, count in Counter(_top_level_names(path)).items() if count > 1)


def test_no_test_module_defines_the_same_name_twice():
    files = sorted((ROOT / "tests").glob("*.py"))
    assert files, "测试目录没找到——路径不对的话这条会假绿"
    dupes = [f"{path.name}: {', '.join(_repeated(path))}" for path in files if _repeated(path)]
    assert not dupes, (
        "同一个文件里重名定义，后一个会静默覆盖前一个（前一份永不执行）：\n  "
        + "\n  ".join(dupes)
    )


def test_the_scan_itself_catches_a_duplicate(tmp_path):
    """自检：喂一份已知重复的样本给同一个扫描函数，必须报出来。

    没有这一步，上面那条只证明"当前仓库没重名"，不证明"以后出现重名会红"——
    扫描逻辑写错（比如只取最后一条名字、或按文件去重）时它会一直绿。
    """
    sample = tmp_path / "test_sample.py"
    sample.write_text("def test_a():\n    pass\n\n\ndef test_a():\n    pass\n", encoding="utf-8")
    assert _repeated(sample) == ["test_a"]

    clean = tmp_path / "test_clean.py"
    clean.write_text("def test_a():\n    pass\n\n\ndef test_b():\n    pass\n", encoding="utf-8")
    assert _repeated(clean) == []
