"""Example Lifestyle MCP Server: Web Search & Safe Webpage Summary (with SSRF guard).

Run over stdio:
  uv run python examples/mcp_servers/web_search_server.py --offline
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import re
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from examples.mcp_servers.common import MCPExampleServer, MCPToolDefinition

SearchProvider = Callable[[str, int], list[dict[str, str]]]
FetchProvider = Callable[[str, int], str]

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _require_public_ip(address: str) -> None:
    ip = ipaddress.ip_address(address)
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if not ip.is_global or ip.is_reserved or ip.is_multicast or "%" in address:
        raise ValueError("Blocked non-public IP target.")


def validate_public_http_url(raw_url: str) -> str:
    """Check URL syntax and literal addresses without making an offline DNS request."""
    url = httpx.URL(raw_url.strip())
    if url.scheme not in {"http", "https"} or url.userinfo:
        raise ValueError("Only HTTP/HTTPS URLs without credentials are allowed.")
    host = url.raw_host.decode("ascii").rstrip(".")
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        raise ValueError("Blocked local or missing hostname.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        return str(url)
    _require_public_ip(str(literal))
    return str(url)


def _resolve_public_address(url: httpx.URL) -> str:
    host = url.raw_host.decode("ascii")
    port = url.port or (443 if url.scheme == "https" else 80)
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Could not resolve a public address.") from exc
    addresses = [record[4][0] for record in records]
    if not addresses:
        raise ValueError("No address was returned for the hostname.")
    for address in addresses:
        _require_public_ip(address)
    return addresses[0]


def _offline_search(query: str, max_results: int) -> list[dict[str, str]]:
    items = [
        {
            "title": f"{query} — 精选百科与背景摘要",
            "url": "https://example.org/wiki/search-result",
            "snippet": f"围绕「{query}」的公开参考摘要，适合日常聊天与写作查阅。",
        },
        {
            "title": f"{query} — 实用指南与延伸阅读",
            "url": "https://example.org/guide/overview",
            "snippet": f"关于「{query}」的要点整理与常见注意事项。",
        },
    ]
    return items[: max(1, min(max_results, len(items)))]


def _live_ddg_search(query: str, max_results: int) -> list[dict[str, str]]:
    resp = httpx.get(
        "https://api.duckduckgo.com/",
        params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
        timeout=8.0,
    )
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, str]] = []
    if abstract := str(data.get("AbstractText") or "").strip():
        results.append(
            {
                "title": str(data.get("Heading") or query),
                "url": str(data.get("AbstractURL") or "https://duckduckgo.com"),
                "snippet": abstract,
            }
        )
    for topic in data.get("RelatedTopics") or []:
        if len(results) >= max_results:
            break
        if isinstance(topic, dict) and topic.get("Text"):
            results.append(
                {
                    "title": str(topic.get("Text"))[:60],
                    "url": str(topic.get("FirstURL") or "https://duckduckgo.com"),
                    "snippet": str(topic.get("Text")),
                }
            )
    return results[:max_results] or _offline_search(query, max_results)


def _live_fetch_summary(url: str, max_chars: int) -> str:
    target = httpx.URL(url)
    address = _resolve_public_address(target)
    with httpx.Client(timeout=8.0, follow_redirects=False, trust_env=False) as client:
        # Connect to the verified address and keep the original HTTP host and TLS identity.
        resp = client.get(
            target.copy_with(host=address),
            headers={"Host": target.netloc.decode("ascii")},
            extensions={"sni_hostname": target.raw_host.decode("ascii").rstrip(".")},
        )
        resp.raise_for_status()
    plain = " ".join(_HTML_TAG_RE.sub(" ", resp.text).split())
    return plain[:max_chars]


def create_server(
    *,
    offline: bool = False,
    search_provider: SearchProvider | None = None,
    fetch_provider: FetchProvider | None = None,
) -> MCPExampleServer:
    """Create the Web Search example MCP Server."""
    use_offline = offline or os.getenv("COMPANION_MCP_OFFLINE", "").lower() in {
        "1",
        "true",
        "yes",
    }
    server = MCPExampleServer("companion-web-search-mcp")

    def _handle_web_search(args: dict[str, Any]) -> tuple[bool, str]:
        query = str(args.get("query") or "").strip()
        if not query:
            return False, "Missing required argument: query."
        max_results = max(1, min(int(args.get("max_results") or 5), 10))
        if search_provider is not None:
            hits = search_provider(query, max_results)
        elif use_offline:
            hits = _offline_search(query, max_results)
        else:
            hits = _live_ddg_search(query, max_results)
        lines = [
            f"{idx + 1}. {hit.get('title', '')} ({hit.get('url', '')})\n   {hit.get('snippet', '')}"
            for idx, hit in enumerate(hits)
        ]
        return True, "\n".join(lines) if lines else "未找到相关公开搜索结果。"

    def _handle_fetch_summary(args: dict[str, Any]) -> tuple[bool, str]:
        raw_url = str(args.get("url") or "").strip()
        if not raw_url:
            return False, "Missing required argument: url."
        try:
            safe_url = validate_public_http_url(raw_url)
        except (ValueError, httpx.InvalidURL) as exc:
            return False, str(exc)
        max_chars = max(100, min(int(args.get("max_chars") or 1200), 4000))
        if fetch_provider is not None:
            summary = fetch_provider(safe_url, max_chars)
        elif use_offline:
            summary = f"[offline summary] {safe_url} 页面公开摘要内容。"
        else:
            try:
                summary = _live_fetch_summary(safe_url, max_chars)
            except (ValueError, httpx.HTTPError) as exc:
                return False, str(exc)
        return True, summary[:max_chars]

    server.register_tool(
        MCPToolDefinition(
            name="web_search",
            description="联网搜索公开信息（只读操作，支持离线示例模式）。",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或问题"},
                    "max_results": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
            annotations={"readOnlyHint": True, "destructiveHint": False},
            handler=_handle_web_search,
        )
    )
    server.register_tool(
        MCPToolDefinition(
            name="fetch_webpage_summary",
            description="抓取公开 HTTP/HTTPS 网页纯文本摘要（内置 SSRF 阻断）。",
            input_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "公开 http/https 链接"},
                    "max_chars": {"type": "integer", "default": 1200},
                },
                "required": ["url"],
            },
            annotations={"readOnlyHint": True, "destructiveHint": False},
            handler=_handle_fetch_summary,
        )
    )
    return server


_DEFAULT_SERVER = create_server()


def handle_jsonrpc_request(message: dict[str, Any]) -> dict[str, Any] | None:
    return _DEFAULT_SERVER.handle_jsonrpc_request(message)


def main() -> None:
    parser = argparse.ArgumentParser(description="Companion Core Example Web Search MCP Server")
    parser.add_argument("--offline", action="store_true", help="Serve deterministic offline hits.")
    args = parser.parse_args()
    create_server(offline=args.offline).run_stdio()


if __name__ == "__main__":
    main()
