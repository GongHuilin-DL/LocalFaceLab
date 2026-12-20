"""SSRF guard for user-supplied image URLs (design doc §8.6).

Literal-IP hosts are checked directly (no DNS). Hostnames are resolved and
EVERY resolved address must be public. Known caveat (documented): check-then-
fetch TOCTOU / DNS rebinding is not fully mitigated in the prototype.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeUrl(ValueError):
    pass


_ALLOWED_SCHEMES = ("http", "https")
_BAD_HOST_SUFFIXES = (".local", ".internal", ".lan", ".home")
_PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "224.0.0.0/4", "240.0.0.0/4",
    "::1/128", "::/128", "fc00::/7", "fe80::/10", "ff00::/8",
)]


def _is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return not any(addr in net for net in _PRIVATE_NETS)


def assert_url_safe(url: str, resolver=None):
    """Return parsed url if safe; raise UnsafeUrl otherwise."""
    resolver = resolver or (lambda host, port: socket.getaddrinfo(host, port))
    if len(url) > 2048:
        raise UnsafeUrl("url too long")
    p = urlsplit(url)
    if p.scheme.lower() not in _ALLOWED_SCHEMES:
        raise UnsafeUrl(f"scheme not allowed: {p.scheme or '(none)'}")
    if p.username or p.password:
        raise UnsafeUrl("credentials in url not allowed")
    host = p.hostname
    if not host:
        raise UnsafeUrl("missing host")
    host_l = host.strip(".").lower()
    if host_l == "localhost" or host_l.endswith(_BAD_HOST_SUFFIXES):
        raise UnsafeUrl(f"host not allowed: {host}")

    port = p.port or (443 if p.scheme.lower() == "https" else 80)

    # literal IP fast path — no DNS involved
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not _is_public(host):
            raise UnsafeUrl(f"non-public literal address: {host}")
        return p

    try:
        # NOTE: catch OSError (parent of socket.gaierror), not gaierror alone
        infos = resolver(host, port)
    except (socket.gaierror, OSError) as e:
        raise UnsafeUrl(f"cannot resolve host: {e}") from e
    if not infos:
        raise UnsafeUrl("host did not resolve to any address")
    for info in infos:
        ip = info[4][0]
        if not _is_public(ip):
            raise UnsafeUrl(f"host resolves to non-public address: {ip}")
    return p
