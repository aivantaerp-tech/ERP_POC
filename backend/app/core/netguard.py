"""SSRF guard for outbound calls to user-supplied URLs (webhooks).

* At definition time: https only, no credentials in the URL, no private/loopback/link-local/reserved targets
  (IP literals and hostnames that currently resolve to such addresses are rejected).
* At delivery time: the hostname is resolved again, every address must be public, and the request is sent to
  the vetted IP (Host header + TLS SNI keep the original name), so DNS rebinding between check and connect
  does not help an attacker. Redirects are never followed.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

from app.core.config import get_settings

_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".home.arpa")


class UnsafeTarget(ValueError):
    pass


def is_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    addr = ipaddress.ip_address(ip) if isinstance(ip, str) else ip
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return bool(addr.is_global and not addr.is_multicast and not addr.is_reserved)


def _allow_private() -> bool:
    return get_settings().webhook_allow_private_targets


def parse_target(url: str) -> tuple[str, int, str]:
    """Returns (host, port, url). Raises UnsafeTarget for anything but a plain https URL."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise UnsafeTarget("target_url must use https")
    if parts.username or parts.password:
        raise UnsafeTarget("target_url must not contain credentials")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeTarget("target_url has no host")
    try:
        port = parts.port or 443
    except ValueError:
        raise UnsafeTarget("target_url has an invalid port")
    return host, port, url


def _literal_ip(host: str):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({i[4][0] for i in infos})


async def check_target_url(url: str) -> None:
    """Definition-time check. DNS failures are tolerated here (delivery re-checks)."""
    host, port, _ = parse_target(url)
    if _allow_private():
        return
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeTarget("target_url points to a local host name")
    ip = _literal_ip(host)
    if ip is not None:
        if not is_public_ip(ip):
            raise UnsafeTarget("target_url points to a private or reserved address")
        return
    try:
        addrs = await asyncio.wait_for(_resolve(host, port), timeout=3)
    except (OSError, asyncio.TimeoutError):
        return
    if any(not is_public_ip(a) for a in addrs):
        raise UnsafeTarget("target_url resolves to a private or reserved address")


async def pinned_request_args(url: str) -> tuple[str, dict, dict]:
    """Delivery-time: resolve, vet every address, and return (url_with_ip, extra_headers, httpx_extensions)."""
    host, port, _ = parse_target(url)
    if _allow_private():
        return url, {}, {}
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeTarget("target host is local")
    ip = _literal_ip(host)
    if ip is not None:
        if not is_public_ip(ip):
            raise UnsafeTarget("target address is private or reserved")
        return url, {}, {}
    addrs = await asyncio.wait_for(_resolve(host, port), timeout=5)
    if not addrs:
        raise UnsafeTarget("target host does not resolve")
    if any(not is_public_ip(a) for a in addrs):
        raise UnsafeTarget("target host resolves to a private or reserved address")
    chosen = addrs[0]
    parts = urlsplit(url)
    netloc_host = f"[{chosen}]" if ":" in chosen else chosen
    netloc = f"{netloc_host}:{parts.port}" if parts.port else netloc_host
    pinned = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
    host_header = host if not parts.port else f"{host}:{parts.port}"
    return pinned, {"Host": host_header}, {"sni_hostname": host}
