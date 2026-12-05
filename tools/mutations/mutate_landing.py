"""做题页三栏的变异检验（B-86）：证明那几条判据在管**这一屏的形状**，不是在管措辞。

判定三档由 `_runner.judge()` 统一给（**只认 `rc == 1`**）：

    DETECTED  变异后 pytest 退出码 1 —— 真被抓住
    MISSED    变异后仍全绿 —— 这条测试没在管这事
    INVALID   锚点没命中 / 收集失败 —— **不算抓住**

## 每条变异对应一种"真会犯的错"

- M1 编号写错/顺序反了：人在还不知道题目是什么的时候，先读到"会被怎么判"；
- M2 判分预告"顺手写得更有用一点"，把期望值写进去——最像好意的一次泄题；
- M3 题面压成一段：1/2/3 步的结构没了，读起来是一坨要求；
- M4 忘了判"已交卷"：回访的人看到的是"你还没做"的三栏，报告入口被挤到下面；
- M5 窄屏不回落：手机上三栏挤成竖排残片；
- M6 分栏挪进共享层：报告页跟着变三栏，"期望 vs 实际"从面贴面变成上下堆叠；
- M7 中栏不分节：黑块、地址、次数、表格、按钮一路平铺，看不出哪几行是一件事（B-89）；
- M8 栏标题去掉序号徽章：编号退回正文大小，一屏三块读不出先后。
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "src" / "arena").is_dir())
os.chdir(_ROOT)

from _runner import run_mutations  # 同目录；判定只有一处实现

HS = Path("src/arena/hosting.py")
API = Path("src/arena/submission_api.py")
UI = Path("src/arena/ui.py")
T = "tests/test_landing_columns.py"

MUTATIONS = [
    ("M1 栏目标号写错（三栏顺序不再是读的顺序）",
     HS,
     "'<h2><span class=\"num\">1</span>题面</h2>'",
     "'<h2><span class=\"num\">2</span>题面</h2>'",
     f"{T}::test_three_columns_in_reading_order"),

    ("M2 判分预告顺手把期望值写进去（最像好意的一次泄题）",
     API,
     '"产物里的数值要和题面算出来的一致"',
     '"产物里的 total_amount 要是 1837.99"',
     f"{T}::test_the_preview_never_leaks_the_answer_or_the_machine_names"),

    ("M3 题面压成一段（1/2/3 步的结构没了）",
     HS,
     'f"<p>{html.escape(line)}</p>" for line in paragraphs',
     'f"<p>{html.escape(line)}</p>" for line in [" ".join(paragraphs)]',
     f"{T}::test_the_scenario_column_keeps_its_line_breaks"),

    ("M4 忘了判「已交卷」（回访的人先看到「你还没做」的三栏）",
     HS,
     "    submitted = bool(report_url)",
     "    submitted = False",
     f"{T}::test_the_revisited_page_has_no_three_columns"),

    ("M5 窄屏不回落（手机上三栏挤成竖排残片）",
     HS,
     "@media (max-width: 1000px) { .cols { grid-template-columns: 1fr; } }",
     "/* 变异：窄屏不再回落 */",
     f"{T}::test_narrow_screens_fall_back_to_one_column"),

    ("M6 分栏挪进共享层（报告页跟着变三栏）",
     UI,
     "* { box-sizing: border-box; }",
     "* { box-sizing: border-box; }\n.cols { display: grid; }",
     f"{T}::test_the_columns_rule_lives_in_the_landing_page_not_the_shared_layer"),

    ("M7 中栏不分节（黑块、前缀、次数、表格、按钮一路平铺）",
     HS,
     "'<div class=\"sec\"><h3>这道题有哪些工具</h3><table>'",
     "'<div><h3>这道题有哪些工具</h3><table>'",
     f"{T}::test_the_middle_column_is_split_into_labelled_sections"),

    ("M8 栏标题去掉序号徽章（层级退回成正文大小）",
     HS,
     "'<h2><span class=\"num\">3</span>判分预告</h2>'",
     "'<h2>判分预告</h2>'",
     f"{T}::test_three_columns_in_reading_order"),
]


def main() -> int:
    return run_mutations(MUTATIONS, temp_prefix="pt-landing-")


if __name__ == "__main__":
    raise SystemExit(main())
