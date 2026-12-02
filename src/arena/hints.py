"""任务作者手写的分层提示；领取与去重由会话数据库负责。"""

from __future__ import annotations

import json
from pathlib import Path


class HintError(ValueError):
    pass


def load_catalog(tasks_dir: str | Path) -> dict[str, tuple[str, str, str]]:
    catalog = {}
    for path in sorted((Path(tasks_dir) / "hints").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        levels = data.get("levels") if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get("task_id") != path.stem or not isinstance(levels, list) or len(levels) != 3:
            raise HintError(f"{path.name}: task_id 或 levels 与文件不符")
        if any(not isinstance(value, str) or not value.strip() for value in levels):
            raise HintError(f"{path.name}: 三层提示都必须是非空文字")
        catalog[path.stem] = tuple(levels)
    return catalog
