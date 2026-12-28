"""URL fetching with HTML → Markdown conversion."""

from __future__ import annotations

import ipaddress
import json
import logging
import random
import socket
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 10.0
_DEFAULT_MAX_CHARS = 10_000
_MAX_REDIRECTS = 5
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0",
]


class EgressBlockedError(ValueError):
    """URL 出口校验拒绝（协议 / 非公网 IP / 重定向越界）。"""


def _resolve_host_ips(host: str) -> list[str]:
    """解析主机名到 IP 列表（供出口校验；测试可 monkeypatch）。"""
    if not host:
        raise EgressBlockedError("URL has no hostname")
    try:
        # 字面量 IP 直接校验，不交给 DNS（也避免被解析器映射/绕过）
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [host]
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise EgressBlockedError(f"cannot resolve host {host!r}: {exc}") from exc
    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if addr not in ips:
            ips.append(addr)
    if not ips:
        raise EgressBlockedError(f"host {host!r} resolved to no address")
    return ips


def _is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False
    return bool(addr.is_global)


def _validate_egress_url(url: str) -> None:
    """校验待请求 URL：仅 http/https，且解析出的每个 IP 都是公网地址。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise EgressBlockedError(f"scheme not allowed: {parsed.scheme!r}")
    host = parsed.hostname
    if not host:
        raise EgressBlockedError("URL has no hostname")
    for ip in _resolve_host_ips(host):
        if not _is_public_ip(ip):
            raise EgressBlockedError(
                f"blocked non-public address {ip} for host {host!r}"
            )


def _build_headers() -> dict[str, str]:
    return {
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7",
    }


def _fetch_following_redirects(
    url: str, headers: dict[str, str], timeout: float
):
    """P1-05：不关闭证书校验；不交给 httpx 自动跟随重定向，逐跳校验
    URL 与解析出的 IP（公网限制），避免重定向到内网/云 metadata。
    """
    current_url = url
    response = None
    for hop in range(_MAX_REDIRECTS + 1):
        _validate_egress_url(current_url)
        response = httpx.get(
            current_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
            verify=True,
        )
        status = int(getattr(response, "status_code", 200) or 200)
        if status not in _REDIRECT_STATUSES:
            response.raise_for_status()
            break
        location = (getattr(response, "headers", None) or {}).get("location")
        if not location:
            response.raise_for_status()
            break
        if hop >= _MAX_REDIRECTS:
            raise EgressBlockedError(
                f"too many redirects (>{_MAX_REDIRECTS})"
            )
        current_url = urljoin(current_url, str(location))

    if response is None:
        raise EgressBlockedError("no response received")
    final_url = str(getattr(response, "url", "") or current_url)
    _validate_egress_url(final_url)
    return response, final_url


def _html_to_markdown(body: str) -> str:
    try:
        from markdownify import markdownify
    except ImportError:
        # markdownify 不可用，返回原始 HTML
        return body
    markdown = markdownify(body, strip=["script", "style", "nav", "footer"])
    cleaned: list[str] = []
    prev_blank = False
    for line in markdown.splitlines():
        is_blank = not line.strip()
        if is_blank and prev_blank:
            continue
        cleaned.append(line)
        prev_blank = is_blank
    return "\n".join(cleaned)


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) > max_chars:
        return text[:max_chars] + "\n... [truncated]", True
    return text, False


def _success_payload(response, final_url: str, max_chars: int) -> dict:
    headers = getattr(response, "headers", None) or {}
    content_type = headers.get("content-type", "")
    body = response.text
    if "text/html" in content_type or "application/xhtml" in content_type:
        body = _html_to_markdown(body)
    text, truncated = _truncate(body, max_chars)
    return {
        "status": "ok",
        "url": final_url,
        "content_type": content_type,
        "markdown": text,
        "char_count": len(text),
        "truncated": truncated,
    }


def read_url(
    url: str,
    max_chars: int = _DEFAULT_MAX_CHARS,
    timeout: float = _DEFAULT_TIMEOUT,
) -> str:
    """Fetch a URL and convert HTML to Markdown.

    Args:
        url: The URL to fetch.
        max_chars: Maximum characters to return (default 10000).
        timeout: Request timeout in seconds (default 10).

    Returns:
        JSON string with fetched content.
    """
    if not url or not url.strip():
        return json.dumps({
            "status": "error",
            "error": "url is required",
        }, ensure_ascii=False)

    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    try:
        response, final_url = _fetch_following_redirects(
            url, _build_headers(), timeout
        )
        payload = _success_payload(response, final_url, max_chars)
        return json.dumps(payload, ensure_ascii=False)
    except EgressBlockedError as exc:
        return json.dumps({
            "status": "error",
            "error": f"blocked by egress policy: {exc}",
            "url": url,
        }, ensure_ascii=False)
    except httpx.TimeoutException:
        return json.dumps({
            "status": "error",
            "error": f"request timed out after {timeout}s",
            "url": url,
        }, ensure_ascii=False)
    except httpx.HTTPStatusError as exc:
        return json.dumps({
            "status": "error",
            "error": f"HTTP {exc.response.status_code}: {exc.response.reason_phrase}",
            "url": url,
        }, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001  抓取任意失败（网络、编码、解析）都作为 JSON 值返回给 LLM，工具调用不中断
        logger.warning("read_url failed for %r: %s", url, exc)
        return json.dumps({
            "status": "error",
            "error": f"fetch failed: {exc}",
            "url": url,
        }, ensure_ascii=False)
