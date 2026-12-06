"""版本锚点兜底的变异检验（B-88）。

判定三档由 `_runner.judge()` 统一给（**只认 `rc == 1`**）：

    DETECTED  变异后 pytest 退出码 1 —— 真被抓住
    MISSED    变异后仍全绿 —— 这条测试没在管这事
    INVALID   锚点没命中 / 收集失败 —— **不算抓住**

两条变异对应那次真人走查撞出来的两种"看起来合理"的写法：

- M1 契约改回只认十六进制：读不到 git 的机器上，学生做完题在**交卷**那一步拿到 422，
  而错误文案说的是"报告不符合 schema"——像他交错了东西，其实是契约与生产方矛盾；
- M2 兜底时造一个哈希（`0000000`）：校验是过了，但"这份分是哪版任务算的"从此是假话。
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "src" / "arena").is_dir())
os.chdir(_ROOT)

from _runner import run_mutations  # 同目录；判定只有一处实现

SCHEMA = Path("docs/diagnosis-report.schema.json")
API = Path("src/arena/submission_api.py")
T = "tests/test_submission_api.py"

MUTATIONS = [
    ("M1 契约只认十六进制（读不到 git 的机器上交卷 422）",
     SCHEMA,
     '"^(?:[0-9a-f]{7,40}|unknown)$"',
     '"^[0-9a-f]{7,40}$"',
     f"{T}::test_a_machine_without_git_still_gets_a_usable_report"),

    ("M2 兜底时造一个哈希（版本锚点变成假话）",
     API,
     'or repo_head()',
     'or ("0000000" if repo_head() == "unknown" else repo_head())',
     f"{T}::test_a_machine_without_git_still_gets_a_usable_report"),
]


def main() -> int:
    return run_mutations(MUTATIONS, temp_prefix="pt-gitfb-")


if __name__ == "__main__":
    raise SystemExit(main())
