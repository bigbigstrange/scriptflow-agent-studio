"""CLI-Anything 传输层：直连运行中的 ScriptFlow Web/MCP 服务（真实后端执行 + Word 导出）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:3088"
_DEFAULT_TIMEOUT = 150.0


def _load_dotenv_values() -> dict[str, str]:
    """轻量读取项目根目录 .env，避免本机调用每次手输 MCP_API_KEY。"""
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[2] / ".env",
    ]
    for env_path in candidates:
        if env_path.is_file():
            values: dict[str, str] = {}
            try:
                for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    values[key.strip()] = val.strip().strip('"').strip("'")
            except OSError:
                continue
            return values
    return {}


def resolve_connection(
    base_url: str | None = None,
    api_key: str | None = None,
    operator: str | None = None,
) -> tuple[str, str, str]:
    dotenv = _load_dotenv_values()
    resolved_url = (
        (base_url or "").strip()
        or os.getenv("SCRIPTFLOW_URL", "").strip()
        or dotenv.get("SCRIPTFLOW_URL", "").strip()
        or DEFAULT_BASE_URL
    ).rstrip("/")
    resolved_key = (
        (api_key or "").strip()
        or os.getenv("SCRIPTFLOW_API_KEY", "").strip()
        or os.getenv("MCP_API_KEY", "").strip()
        or dotenv.get("SCRIPTFLOW_API_KEY", "").strip()
        or dotenv.get("MCP_API_KEY", "").strip()
    )
    resolved_op = (
        (operator or "").strip()
        or os.getenv("SCRIPTFLOW_OPERATOR", "").strip()
        or "CLI-Anything"
    )
    return resolved_url, resolved_key, resolved_op


class ScriptFlowClientError(RuntimeError):
    """调用 ScriptFlow 后端失败时的可读异常。"""

    def __init__(self, message: str, *, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class ScriptFlowClient:
    """直连运行中 ScriptFlow 后端的同步客户端（复用 /mcp 与 /api/export/docx）。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        operator: str | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        http_client: httpx.Client | None = None,
    ) -> None:
        resolved_url, resolved_key, resolved_op = resolve_connection(base_url, api_key, operator)
        self.base_url = resolved_url
        self.api_key = resolved_key
        self.operator = resolved_op
        self.timeout = timeout
        self._injected_client = http_client
        self._req_id = 0

    def _headers(self, *, mcp: bool = False) -> dict[str, str]:
        headers: dict[str, str] = {
            "X-Operator-Name": quote(self.operator, safe=""),
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
            headers["X-API-Key"] = self.api_key
        if mcp:
            headers["Content-Type"] = "application/json"
            headers["Accept"] = "application/json, text/event-stream"
        return headers

    def _request(self, method: str, path: str, *, json_body: Any = None, mcp: bool = False) -> httpx.Response:
        url = f"{self.base_url}{path}"
        try:
            if self._injected_client is not None:
                return self._injected_client.request(
                    method,
                    path,
                    json=json_body,
                    headers=self._headers(mcp=mcp),
                )
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                return client.request(
                    method,
                    url,
                    json=json_body,
                    headers=self._headers(mcp=mcp),
                )
        except httpx.HTTPError as exc:
            raise ScriptFlowClientError(
                f"无法连接 ScriptFlow 服务（{self.base_url}）：{exc}。请确认网站已启动，或用 --url 指定正确地址。"
            ) from exc

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """调用服务端标准 MCP 工具并解包结构化结果。"""
        self._req_id += 1
        resp = self._request(
            "POST",
            "/mcp",
            json_body={
                "jsonrpc": "2.0",
                "id": self._req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            },
            mcp=True,
        )
        if resp.status_code == 401:
            raise ScriptFlowClientError(
                "鉴权失败（401）：请通过 --api-key、环境变量 SCRIPTFLOW_API_KEY / MCP_API_KEY 或项目 .env 配置有效密钥。",
                status_code=401,
            )
        if resp.status_code == 503:
            raise ScriptFlowClientError(
                "服务已暂时关闭（503）：管理员设置了 MCP_ENABLED=false。",
                status_code=503,
            )
        if resp.status_code >= 400:
            raise ScriptFlowClientError(
                f"请求失败（HTTP {resp.status_code}）：{resp.text[:300]}",
                status_code=resp.status_code,
            )
        data = resp.json()
        if "error" in data:
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise ScriptFlowClientError(f"协议错误：{msg}", payload=err)
        result = data.get("result") or {}
        if result.get("isError"):
            content = result.get("content") or []
            text = content[0].get("text", "工具执行失败") if content and isinstance(content[0], dict) else "工具执行失败"
            raise ScriptFlowClientError(text, payload=result)
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        content = result.get("content") or []
        if content and isinstance(content[0], dict) and content[0].get("text"):
            try:
                parsed = json.loads(content[0]["text"])
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                return {"text": content[0]["text"]}
        return {}

    def list_tools(self) -> list[dict[str, Any]]:
        self._req_id += 1
        resp = self._request(
            "POST",
            "/mcp",
            json_body={"jsonrpc": "2.0", "id": self._req_id, "method": "tools/list", "params": {}},
            mcp=True,
        )
        if resp.status_code >= 400:
            raise ScriptFlowClientError(f"获取工具清单失败（HTTP {resp.status_code}）：{resp.text[:200]}", status_code=resp.status_code)
        data = resp.json()
        return list((data.get("result") or {}).get("tools") or [])

    def export_docx(
        self,
        *,
        title: str,
        body: str,
        topic: str = "",
        architecture_id: str = "onion_four_layers",
        official_findings: list[dict[str, Any]] | None = None,
    ) -> bytes:
        """调用真实后端 /api/export/docx 生成口播提词器 Word 二进制流。"""
        blocks = [blk.strip() for blk in body.replace("\r\n", "\n").split("\n\n") if blk.strip()]
        if not blocks:
            blocks = [body.strip() or title.strip()]
        paragraphs = [
            {"id": f"p{idx}", "label": f"第 {idx} 段", "text": text}
            for idx, text in enumerate(blocks, start=1)
        ]
        payload = {
            "title": title.strip() or "留学口播稿",
            "topic": topic.strip() or title.strip(),
            "architecture_id": architecture_id or "onion_four_layers",
            "paragraphs": paragraphs,
            "official_findings": official_findings or [],
        }
        resp = self._request("POST", "/api/export/docx", json_body=payload, mcp=False)
        if resp.status_code >= 400:
            raise ScriptFlowClientError(
                f"导出 Word 失败（HTTP {resp.status_code}）：{resp.text[:200]}",
                status_code=resp.status_code,
            )
        return resp.content
