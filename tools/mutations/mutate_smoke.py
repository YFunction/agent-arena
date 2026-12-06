"""上线自检的变异检验（B-85）：证明那 4 条用例在管**自检有没有退化**，不是在管注释。

判定三档由 `_runner.judge()` 统一给（**只认 `rc == 1`**）：

    DETECTED  变异后 pytest 退出码 1 —— 真被抓住
    MISSED    变异后仍全绿 —— 这条测试没在管这事
    INVALID   锚点没命中 / 收集失败 —— **不算抓住**

## 这一族错误的共同点：自检照样打印"全部走通"

自检是给人在最慌的时候用的（上线前十分钟）。它退化时**不会报错**，只会少走一步、
少看一眼、或者把地址说漏——人看到的仍是满屏 ok。所以每一条变异都对应一种
"看起来过了、其实没验"的形态：

- M1 报告页不看 L2 ⇒ 报告缺"期望 vs 实际"也照样过；
- M2 失败时不带进度 ⇒ 挂在第 3 步却说不出前两步走过没有；
- M3 报错不说地址 ⇒ 一堆端口里不知道该查哪个；
- M4 最后一步悄悄不跑 ⇒ 步骤数少了，人以为 404 那条验过了；
- M5 `detail` 恒空 ⇒ 只报"过了"，不报"看到了什么"，等于没证据。
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "src" / "arena").is_dir())
os.chdir(_ROOT)

from _runner import run_mutations  # 同目录；判定只有一处实现

SM = Path("src/arena/smoke.py")
T = "tests/test_smoke.py"

MUTATIONS = [
    ("M1 报告页不看 L2（缺对照表也报「四层都在」）",
     SM,
     '        (\'class="diffs"\', "L2 期望 vs 实际"),\n',
     "",
     f"{T}::test_the_report_step_checks_the_four_layers_not_just_the_status"),

    ("M2 失败时不带进度（看不出死在哪一步之前）",
     SM,
     '        raise SmokeFailed(f"{title}：{why}", steps)',
     '        raise SmokeFailed(f"{title}：{why}", [])',
     f"{T}::test_a_wrong_admin_token_stops_at_the_session_step_and_says_why"),

    ("M3 连不上时不说是哪个地址",
     SM,
     'f"连不上 {client.host}:{client.port}（{exc}）"',
     'f"连不上（{exc}）"',
     f"{T}::test_cli_against_a_dead_port_exits_1_and_names_the_address"),

    ("M4 最后一步悄悄不跑（404 那条没人验）",
     SM,
     '    ok(title, "做题地址收起来，报告入口顶上")',
     "    return",
     f"{T}::test_the_whole_path_from_link_to_report_is_walked"),

    ("M5 detail 恒空（只报「过了」，不报看到了什么）",
     SM,
     "        steps.append(Step(title, detail))",
     '        steps.append(Step(title, ""))',
     f"{T}::test_the_whole_path_from_link_to_report_is_walked"),
]


def main() -> int:
    return run_mutations(MUTATIONS, temp_prefix="pt-smoke-")


if __name__ == "__main__":
    raise SystemExit(main())
