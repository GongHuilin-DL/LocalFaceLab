"""SSRF guard tests. resolver is injected — no real network/DNS needed."""
import socket

import pytest

from app.core.urlguard import UnsafeUrl, assert_url_safe

_TABLE = {
    "example.com": "93.184.216.34",
    "intranet.example.com": "10.0.0.5",
    "v6.example.com": "::1",
}


def stub_resolver(host, port):
    if host not in _TABLE:
        raise socket.gaierror(2, f"name does not resolve: {host}")
    return [(socket.AF_INET, 1, 6, "", (_TABLE[host], port))]


OK_CASES = [
    "http://example.com/a.jpg",
    "https://example.com/a.jpg",
]

REJECT_CASES = [
    "ftp://example.com/a.jpg",               # scheme
    "file:///etc/passwd",                    # scheme
    "http://user:pw@example.com/",           # credentials
    "http://localhost/x",                    # bad host name
    "http://api.local/x",                    # bad suffix
    "http://127.0.0.1/x",                    # literal loopback
    "http://[::1]/x",                        # literal loopback v6
    "http://10.0.0.5/x",                     # literal private
    "http://169.254.1.1/x",                  # literal link-local
    "http://intranet.example.com/x",         # resolves to private
    "http://v6.example.com/x",               # resolves to ::1
    "http://nonexistent.example.invalid/x",  # resolver failure
]


@pytest.mark.parametrize("url", OK_CASES)
def test_accepted(url):
    assert_url_safe(url, resolver=stub_resolver)


@pytest.mark.parametrize("url", REJECT_CASES)
def test_rejected(url):
    with pytest.raises(UnsafeUrl):
        assert_url_safe(url, resolver=stub_resolver)


def test_long_url_rejected():
    with pytest.raises(UnsafeUrl):
        assert_url_safe("http://example.com/" + "a" * 3000, resolver=stub_resolver)


def test_real_loopback_without_resolver():
    # literal-IP path must not touch DNS at all
    with pytest.raises(UnsafeUrl):
        assert_url_safe("http://127.0.0.1:8000/x")
