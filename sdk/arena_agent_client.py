"""Arena Agent 薄客户端：只做 HTTP 传输与展示，不替 Agent 做任何规划。

它提供五件事：
  1. 取 manifest（题面、工具 schema、限制、产物通道）；
  2. 用 `Authorization: Bearer <会话令牌>` 调工具；
  3. 完整返回非 2xx 的状态码与响应体（不吞、不自动重试）；
  4. 通过题目声明的产物工具上传产物；
  5. 查询服务端账本状态（调用次数、产物 sha256）。

它**不**做分页、重试、参数推导或异常识别——那些是用户 Agent 要考的能力。
"""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class ArenaConnectionError(RuntimeError):
    """连不上服务（网络/地址错误），区别于服务端返回的非 2xx 响应。"""


class ArenaAgentClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 30.0) -> None:
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url 不能为空")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("token 不能为空")
        self.base_url = base_url.strip().rstrip("/")
        self._token = token.strip()
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, Any]:
        url = f"{self.base_url}{path}"
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        })
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                return response.status, (json.loads(raw) if raw else None)
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                body: Any = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                body = raw
            return exc.code, body
        except URLError as exc:
            raise ArenaConnectionError(f"连接 {url} 失败：{exc.reason}") from exc

    def manifest(self) -> dict:
        status, body = self._request("GET", "/agent/manifest")
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"取 manifest 失败（HTTP {status}）：{body!r}")
        return body

    def status(self) -> dict:
        status, body = self._request("GET", "/agent/status")
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"取状态失败（HTTP {status}）：{body!r}")
        return body

    def call_tool(self, name: str, params: dict | None = None) -> tuple[int, Any]:
        """调一次工具；返回 `(HTTP 状态码, 响应体)`，4xx/5xx 也原样返回。"""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("工具名不能为空")
        return self._request("POST", f"/agent/tools/{quote(name.strip(), safe='')}", params or {})

    def upload_artifact(self, path: str, content: str) -> tuple[int, Any]:
        """按 manifest 声明的产物工具提交一份产物；返回 `(HTTP 状态码, 响应体)`。"""
        tool = (self.manifest().get("submission") or {}).get("artifact_tool")
        if not tool:
            raise RuntimeError("这道题的 manifest 没有声明产物工具")
        return self.call_tool(tool, {"path": path, "content": content})
