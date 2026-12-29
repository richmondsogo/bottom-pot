"""
Shared SSRF-safe public HTTPS URL validation utilities.

Used by redirect/custom-domain resolvers and company-logo extractors to guarantee
strict HTTPS-only public destinations and block loopback, private, link-local,
unspecified, multicast, reserved, and cloud-metadata addresses.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Mapping, Protocol, Sequence, runtime_checkable
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

from src.core.exceptions import ResponseTooLargeError, SafetyError


class UnsafeRedirectError(SafetyError, ValueError):
    """Raised when a URL, redirect target, or DNS resolution points to an unsafe non-public destination."""


@runtime_checkable
class DnsResolver(Protocol):
    """Protocol for resolving a hostname and port into raw IP address strings."""

    def resolve(self, hostname: str, port: int = 443) -> Sequence[str]: ...


class SystemDnsResolver:
    """Production DNS resolver backed by ``socket.getaddrinfo``."""

    def resolve(self, hostname: str, port: int = 443) -> Sequence[str]:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        resolved: list[str] = []
        for _, _, _, _, sockaddr in addr_info:
            if sockaddr:
                resolved.append(str(sockaddr[0]))
        return resolved


class StaticDnsResolver:
    """Deterministic offline DNS resolver using an explicit hostname-to-IP mapping."""

    def __init__(self, records: Mapping[str, str | Sequence[str]] | None = None) -> None:
        table: dict[str, tuple[str, ...]] = {}
        if records is not None:
            for host, value in records.items():
                key = (host or "").strip().lower().rstrip(".")
                if isinstance(value, str):
                    table[key] = (value,)
                else:
                    table[key] = tuple(value)
        self._records = table

    def resolve(self, hostname: str, port: int = 443) -> Sequence[str]:
        cleaned = (hostname or "").strip().lower().rstrip(".")
        if cleaned not in self._records:
            raise socket.gaierror(socket.EAI_NONAME, f"Host not in static DNS table: {cleaned}")
        return list(self._records[cleaned])


_DEFAULT_DNS_RESOLVER: DnsResolver = SystemDnsResolver()
_active_dns_resolver: ContextVar[DnsResolver | None] = ContextVar(
    "url_safety_active_dns_resolver",
    default=None,
)


def get_dns_resolver() -> DnsResolver:
    """Return the active context DNS resolver, defaulting to ``SystemDnsResolver``."""
    active = _active_dns_resolver.get()
    return active if active is not None else _DEFAULT_DNS_RESOLVER


@contextmanager
def use_dns_resolver(resolver: DnsResolver | None) -> Iterator[DnsResolver]:
    """Bind *resolver* for the current context, restoring the previous binding on exit."""
    token = _active_dns_resolver.set(resolver)
    try:
        yield get_dns_resolver()
    finally:
        _active_dns_resolver.reset(token)

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
})

_BLOCKED_SUFFIXES: tuple[str, ...] = (
    ".local",
    ".internal",
    ".localhost",
    ".arpa",
    ".home.arpa",
)


def _is_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_ip(ip_obj.ipv4_mapped)
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def resolve_safe_public_ips(
    hostname: str,
    port: int = 443,
    *,
    resolver: DnsResolver | None = None,
) -> list[str]:
    """
    Resolve *hostname* to verified public IP address strings, or raise ``UnsafeRedirectError``.

    Checks blocklisted hostnames/suffixes, raw IP literals, and every record returned
    by *resolver* (defaulting to the active context resolver or ``SystemDnsResolver``).
    """
    cleaned = (hostname or "").strip().lower().rstrip(".")
    if not cleaned:
        raise UnsafeRedirectError("Empty hostname")
    if cleaned in _BLOCKED_HOSTNAMES or cleaned.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeRedirectError(f"Blocked internal/metadata hostname: {cleaned}")

    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if not _is_public_ip(ip_obj):
            raise UnsafeRedirectError(f"Blocked non-public IP literal: {cleaned}")
        return [str(ip_obj)]

    if "." not in cleaned:
        raise UnsafeRedirectError(f"Non-FQDN hostname rejected: {cleaned}")

    active_resolver = resolver if resolver is not None else get_dns_resolver()
    try:
        raw_ips = active_resolver.resolve(cleaned, port)
    except OSError as exc:
        raise UnsafeRedirectError(f"DNS resolution failed for {cleaned}: {exc}") from exc

    if not raw_ips:
        raise UnsafeRedirectError(f"DNS returned no records for {cleaned}")

    resolved_ips: list[str] = []
    for raw_entry in raw_ips:
        raw_ip = str(raw_entry)
        if "%" in raw_ip:
            raise UnsafeRedirectError(f"Scoped IP address rejected for {cleaned}")
        try:
            resolved_ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise UnsafeRedirectError(f"Malformed resolved IP for {cleaned}: {raw_ip}") from exc
        if not _is_public_ip(resolved_ip):
            raise UnsafeRedirectError(f"Hostname {cleaned} resolved to non-public IP {raw_ip}")
        ip_str = str(resolved_ip)
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise UnsafeRedirectError(f"No valid public IP addresses resolved for {cleaned}")
    return resolved_ips


async def resolve_safe_public_ips_async(
    hostname: str,
    port: int = 443,
    *,
    resolver: DnsResolver | None = None,
) -> list[str]:
    """Resolve *hostname* to verified public IP strings without blocking the asyncio event loop."""
    active_resolver = resolver if resolver is not None else get_dns_resolver()
    if isinstance(active_resolver, StaticDnsResolver):
        return resolve_safe_public_ips(hostname, port, resolver=active_resolver)
    return await asyncio.to_thread(resolve_safe_public_ips, hostname, port, resolver=active_resolver)


async def is_safe_public_https_url_async(
    url: str | None,
    *,
    resolve_dns: bool = True,
    resolver: DnsResolver | None = None,
) -> bool:
    """Async counterpart to ``is_safe_public_https_url`` that offloads blocking DNS lookups."""
    if not is_safe_public_https_url(url, resolve_dns=False):
        return False
    if not resolve_dns:
        return True
    assert url is not None
    parts = urlsplit(url.strip())
    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    try:
        port = parts.port or 443
    except ValueError:
        return False
    try:
        await resolve_safe_public_ips_async(hostname, port, resolver=resolver)
    except UnsafeRedirectError:
        return False
    return True


class PublicPinningNetworkBackend(httpcore.AnyIOBackend):
    """
    httpcore network backend that pins outbound TCP connections to a validated public IP.

    ``httpcore.AsyncHTTPConnection`` preserves the original hostname on ``self._origin`` for
    both the HTTP ``Host`` header and TLS SNI / SAN certificate verification while passing
    ``host`` here solely for ``connect_tcp``. Resolving and dialing the validated IP inside
    ``connect_tcp`` removes the DNS TOCTOU gap between pre-flight URL checks and direct TCP
    socket establishment (effective when traffic uses this transport directly without an
    external proxy or overridden mock transport).
    """

    def __init__(self, *, resolver: DnsResolver | None = None) -> None:
        super().__init__()
        self._resolver = resolver

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            validated_ips = await resolve_safe_public_ips_async(host, port, resolver=self._resolver)
        except UnsafeRedirectError as exc:
            raise httpcore.ConnectError(str(exc)) from exc

        last_exc: Exception | None = None
        for ip_addr in validated_ips:
            try:
                return await super().connect_tcp(
                    ip_addr,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except httpcore.ConnectError as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc


def create_ssrf_safe_async_client(
    *,
    resolver: DnsResolver | None = None,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """
    Create an ``httpx.AsyncClient`` configured for SSRF-hardened fetching:
    - ``follow_redirects=False`` by default
    - ``trust_env=False`` so environment proxies cannot bypass destination checks or IP pinning
    - Direct ``PublicPinningNetworkBackend`` bound to the async connection pool
    """
    trust_env = kwargs.pop("trust_env", False)
    if "transport" not in kwargs:
        transport = httpx.AsyncHTTPTransport(trust_env=trust_env)
        if hasattr(transport, "_pool") and hasattr(transport._pool, "_network_backend"):
            transport._pool._network_backend = PublicPinningNetworkBackend(resolver=resolver)
        kwargs["transport"] = transport
    kwargs.setdefault("follow_redirects", False)
    return httpx.AsyncClient(trust_env=trust_env, **kwargs)


def is_safe_public_https_url(
    url: str | None,
    *,
    resolve_dns: bool = True,
    resolver: DnsResolver | None = None,
) -> bool:
    """
    Validate that *url* is a well-formed public HTTPS URL safe against SSRF.

    - Requires ``https`` scheme.
    - Rejects embedded credentials (user:pass@host) and control characters.
    - Rejects loopback, private RFC1918/ULA, link-local, metadata, and local domains.
    - When ``resolve_dns=True``, resolves host A/AAAA records and rejects if resolution
      fails or yields any non-public IP address.
    """
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or any(ord(ch) < 32 for ch in cleaned):
        return False

    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return False

    if parts.scheme.lower() != "https":
        return False
    if parts.username or parts.password or "@" in parts.netloc:
        return False

    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False
    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(_BLOCKED_SUFFIXES):
        return False

    try:
        ip_obj = ipaddress.ip_address(hostname)
        return _is_public_ip(ip_obj)
    except ValueError:
        pass

    if "." not in hostname:
        return False

    try:
        port = parts.port or 443
    except ValueError:
        return False

    if not resolve_dns:
        return True

    try:
        resolve_safe_public_ips(hostname, port, resolver=resolver)
    except UnsafeRedirectError:
        return False

    return True


def safe_http_url(url: str | None) -> str | None:
    """Return *url* stripped if it is a well-formed ``https://`` or ``http://`` URL, else ``None``.

    Blocks ``javascript:``, ``data:``, ``vbscript:``, ``file:``, embedded credentials,
    and control characters before rendering links in SSR HTML or storing ingested apply URLs.
    """
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if parts.scheme.lower() not in {"https", "http"}:
        return None
    if not (parts.hostname or "").strip():
        return None
    if parts.username or parts.password or "@" in parts.netloc:
        return None
    return cleaned


_REDIRECT_STATUS_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})


async def fetch_public_https_bytes(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float | httpx.Timeout = 20.0,
    max_bytes: int = 3 * 1024 * 1024,
    max_redirects: int = 5,
    resolver: DnsResolver | None = None,
    validate_dns: bool | None = None,
    read_error_body: bool = False,
) -> tuple[int, bytes, httpx.Headers, str]:
    """Perform a streaming GET with per-hop SSRF/HTTPS redirect validation and hard byte cap.

    - Validates the initial URL and every redirect target against ``is_safe_public_https_url``
      (blocking ``http://`` downgrades, private/loopback/metadata IPs, and non-FQDN hosts).
    - Uses ``follow_redirects=False`` and streams chunks fail-closed against *max_bytes*.
    - Automatically skips live DNS resolution only when *client* uses ``httpx.MockTransport``
      and *validate_dns* / *resolver* were not explicitly supplied.
    """
    transport = getattr(client, "_transport", None)
    should_resolve = (
        bool(validate_dns)
        if validate_dns is not None
        else (resolver is not None or not isinstance(transport, httpx.MockTransport))
    )

    current_url = (url or "").strip()
    for hop in range(max(0, int(max_redirects)) + 1):
        if not is_safe_public_https_url(current_url, resolve_dns=False):
            raise UnsafeRedirectError(f"Unsafe or non-HTTPS URL rejected: {current_url}")
        if should_resolve and not await is_safe_public_https_url_async(
            current_url, resolve_dns=True, resolver=resolver
        ):
            raise UnsafeRedirectError(f"Unsafe destination or DNS resolution rejected: {current_url}")

        async with client.stream(
            "GET",
            current_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
        ) as resp:
            status = resp.status_code
            resp_headers = resp.headers
            if status in _REDIRECT_STATUS_CODES:
                location = (resp_headers.get("location") or "").strip()
                if not location:
                    return status, b"", resp_headers, current_url
                if hop >= max(0, int(max_redirects)):
                    raise UnsafeRedirectError(
                        f"Redirect hop limit ({max_redirects}) exceeded for {current_url}"
                    )
                current_url = urljoin(current_url, location)
                continue

            if status >= 400:
                if not read_error_body:
                    return status, b"", resp_headers, current_url
                err_limit = min(max_bytes, 65536)
                err_buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    needed = err_limit - len(err_buf)
                    if needed <= 0:
                        break
                    err_buf.extend(chunk[:needed])
                return status, bytes(err_buf), resp_headers, current_url

            raw_cl = resp_headers.get("content-length")
            if raw_cl is not None:
                try:
                    if int(raw_cl) > max_bytes:
                        raise ResponseTooLargeError(current_url, max_bytes)
                except ValueError:
                    pass

            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                if len(buf) + len(chunk) > max_bytes:
                    raise ResponseTooLargeError(current_url, max_bytes)
                buf.extend(chunk)
            return status, bytes(buf), resp_headers, current_url

    raise UnsafeRedirectError(f"Redirect hop limit ({max_redirects}) exceeded for {url}")


async def fetch_public_https_response(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float | httpx.Timeout = 20.0,
    max_bytes: int = 3 * 1024 * 1024,
    max_redirects: int = 5,
    resolver: DnsResolver | None = None,
    validate_dns: bool | None = None,
    read_error_body: bool = False,
) -> httpx.Response:
    """Wrap ``fetch_public_https_bytes`` into an ``httpx.Response`` with SSRF and byte-cap guarantees."""
    status, body, resp_headers, final_url = await fetch_public_https_bytes(
        client,
        url,
        headers=headers,
        timeout=timeout,
        max_bytes=max_bytes,
        max_redirects=max_redirects,
        resolver=resolver,
        validate_dns=validate_dns,
        read_error_body=read_error_body,
    )
    _stripped_decoded_headers = frozenset({"content-encoding", "content-length", "transfer-encoding"})
    cleaned_headers = httpx.Headers(
        [
            (k, v)
            for k, v in resp_headers.multi_items()
            if k.lower() not in _stripped_decoded_headers
        ]
    )
    return httpx.Response(
        status,
        content=body,
        headers=cleaned_headers,
        request=httpx.Request("GET", final_url),
    )
