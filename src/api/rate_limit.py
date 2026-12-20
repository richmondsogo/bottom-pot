"""Shared spoof-resistant client IP resolution and SlowAPI rate limiter."""

from __future__ import annotations

import ipaddress
import os

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from src.core.settings import settings

_INTERNAL_PROXY_NETS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_internal_proxy_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_internal_proxy_ip(ip_obj.ipv4_mapped)
    if ip_obj.is_multicast or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified:
        return True
    return any(ip_obj in net for net in _INTERNAL_PROXY_NETS if ip_obj.version == net.version)


def _extract_ip_from_xff(xff: str) -> str | None:
    """Select the rightmost non-internal IP in X-Forwarded-For to resist client-prepended spoofing.

    Walking right-to-left skips internal proxy hops (e.g. ``10.0.0.5``) while ignoring any
    attacker-controlled leftmost entries. Falls back to the rightmost valid IP if all entries
    are internal (such as local dev networks).
    """
    entries = [part.strip() for part in (xff or "").split(",") if part.strip()]
    fallback: str | None = None
    for raw in reversed(entries):
        try:
            ip_obj = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if fallback is None:
            fallback = str(ip_obj)
        if not _is_internal_proxy_ip(ip_obj):
            return str(ip_obj)
    return fallback


def _parse_single_ip(raw: str | None) -> str | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def _get_client_ip(request: Request) -> str:
    """Resolve requester IP from forwarded headers only when trust_proxy_headers is enabled or running on Vercel."""
    on_vercel = os.environ.get("VERCEL") == "1"
    if on_vercel:
        vercel_xff = request.headers.get("x-vercel-forwarded-for", "")
        if vercel_xff:
            ip = _extract_ip_from_xff(vercel_xff)
            if ip:
                return ip
        real_ip = _parse_single_ip(request.headers.get("x-real-ip"))
        if real_ip:
            return real_ip
    if settings.trust_proxy_headers or on_vercel:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            ip = _extract_ip_from_xff(xff)
            if ip:
                return ip
        real_ip = _parse_single_ip(request.headers.get("x-real-ip"))
        if real_ip:
            return real_ip
    return get_remote_address(request)


limiter = Limiter(key_func=_get_client_ip)
