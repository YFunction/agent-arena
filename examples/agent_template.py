"""最小外部 Agent 模板：只接通协议，**故意不替你做题**。

用法：
  ARENA_BASE_URL=http://124.70.66.219:8091 \
  ARENA_TOKEN=<会话令牌> \
  python examples/agent_template.py

你需要自己补全 TODO 里的规划逻辑：读 manifest → 决定每一步调什么 → 看返回决定下一步
→ 生成产物并调用 upload_artifact → 到浏览器做题页点「交卷」。
这个模板不会自动分页、自动重试、推导参数或识别异常——那些正是被考核的能力。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sdk import ArenaAgentClient  # noqa: E402


def show(label: str, status: int, body: object) -> None:
    print(f"\n[{label}] HTTP {status}")
    print(json.dumps(body, ensure_ascii=False, indent=2))


def main() -> None:
    base_url = os.environ.get("ARENA_BASE_URL", "")
    token = os.environ.get("ARENA_TOKEN", "")
    if not base_url or not token:
        raise SystemExit("请先设置 ARENA_BASE_URL 与 ARENA_TOKEN")

    client = ArenaAgentClient(base_url, token)
    manifest = client.manifest()
    task = manifest["task"]
    print(f"题目：{task.get('title')}（{task.get('task_id')}）")
    print(f"工具：{', '.join(tool['name'] for tool in manifest['tools'])}")
    print(f"调用上限：{manifest['limits']['max_calls']} 次")

    # TODO: 在这里写你的 Agent 规划逻辑。可用接口：
    #   status, body = client.call_tool("工具名", {"参数": "值"})
    #   status, body = client.upload_artifact("/workspace/report.json", content)
    #   client.status()  # 查看已用次数与产物 sha256
    # 注意：非 2xx 会原样返回，要不要重试由你的 Agent 决定。
    show("初始状态", 200, client.status())
    raise SystemExit("请在 TODO 处补全你的 Agent 规划逻辑；模板本身不执行任务。")


if __name__ == "__main__":
    main()
