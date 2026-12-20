import argparse
import asyncio
import json
import sys
from concurrent.futures import CancelledError
from importlib.util import find_spec
from threading import Event
from typing import Any


MCP_TIME_TOOL_NAME = "mcp_get_current_time"
DEFAULT_TIMEZONE = "Asia/Shanghai"
MCP_TIME_TOOL = {
    "type": "function",
    "function": {
        "name": MCP_TIME_TOOL_NAME,
        "description": "通过本地 MCP 时间服务查询当前时间。回答当前时间时请根据该工具的返回值。",
        "parameters": {
            "type": "object",
            "properties": {
                "timezone": {"type": "string", "description": "IANA 时区，例如 Asia/Shanghai 或 America/New_York"},
            },
            "additionalProperties": False,
        },
    },
}


class MCPTimeError(Exception):
    """An error from the optional MCP time service."""


def current_time(timezone: str = DEFAULT_TIMEZONE, *, stop: Event | None = None) -> dict[str, Any]:
    if not isinstance(timezone, str) or not timezone.strip():
        raise MCPTimeError("请提供有效的时区，例如 Asia/Shanghai。")
    if stop is not None and stop.is_set():
        raise CancelledError
    if find_spec("mcp") is None or find_spec("mcp_server_time") is None:
        raise MCPTimeError("MCP 时间服务依赖未安装。请安装项目的 requirements-mcp.txt。")
    try:
        return asyncio.run(_call_time(timezone, stop))
    except (MCPTimeError, CancelledError):
        raise
    except TimeoutError:
        raise MCPTimeError("等待 MCP 时间服务超时。") from None
    except Exception:
        raise MCPTimeError("无法调用 MCP 时间服务，请检查依赖是否安装完整。") from None


async def _call_time(timezone: str, stop: Event | None) -> dict[str, Any]:
    async with asyncio.timeout(15):
        task = asyncio.create_task(_query(timezone))
        try:
            while not task.done():
                if stop is not None and stop.is_set():
                    raise CancelledError
                await asyncio.wait({task}, timeout=0.1)
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


async def _query(timezone: str) -> dict[str, Any]:
    from mcp import Client, StdioServerParameters

    server = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-X", "utf8", "-m", "mcp_server_time", "--local-timezone", DEFAULT_TIMEZONE],
    )
    tool_name = "get_current_time"
    async with Client(server) as client:
        available = await client.list_tools()
        result = None
        if any(tool.name == tool_name for tool in available.tools):
            result = await client.call_tool(tool_name, {"timezone": timezone})
        identity = client.server_info
        protocol = client.protocol_version

    if result is None:
        raise MCPTimeError("MCP 时间服务未提供 get_current_time。")
    if result.is_error:
        raise MCPTimeError("MCP 时间服务拒绝了该时区，请使用有效的 IANA 名称。")
    data = result.structured_content
    if not isinstance(data, dict) or not all(isinstance(data.get(field), str) for field in ("timezone", "datetime")):
        raise MCPTimeError("MCP 时间服务返回的时间格式无法读取。")
    return {
        "source": identity.name if identity is not None else "mcp-server-time",
        "protocol": protocol,
        "tool": tool_name,
        "data": data,
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="直接验证 MCP 时间服务。")
    parser.add_argument("timezone", nargs="?", default=DEFAULT_TIMEZONE, help="IANA 时区")
    arguments = parser.parse_args()
    try:
        print(json.dumps(current_time(arguments.timezone), ensure_ascii=False, indent=2))
    except MCPTimeError as error:
        parser.exit(1, f"{error}\n")
