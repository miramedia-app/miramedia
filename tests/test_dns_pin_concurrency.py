"""A torrent download connects only to the address that passed the check."""

from __future__ import annotations

import _socket
import socket
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from miramedia.torrents.fetch import _dns_pin, _guarded_fetch_torrent_bytes

_HOST_A = "host-a.pin.test"
_HOST_B = "host-b.pin.test"
_IP_A = "93.184.216.34"
_IP_B = "8.8.4.4"
_REBOUND_IP = "127.0.0.1"


def _is_ip_literal(host: str) -> bool:
    try:
        socket.inet_pton(socket.AF_INET, host)
    except OSError:
        return False
    return True


def _resolved_ip(hostname: str) -> str:
    return str(socket.getaddrinfo(hostname, None)[0][4][0])


@pytest.fixture(autouse=True)
def _dns_answers_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a pin, each name resolves to loopback, as after a DNS rebind."""

    def resolve(host: str, port: object, *_args: object) -> list[tuple]:
        ip = host if _is_ip_literal(host) else _REBOUND_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    monkeypatch.setattr(_socket, "getaddrinfo", resolve)


def test_dns_pin_nested_pins_end_with_their_block() -> None:
    with _dns_pin(_HOST_A, _IP_A):
        with _dns_pin(_HOST_B, _IP_B):
            assert _resolved_ip(_HOST_A) == _IP_A
            assert _resolved_ip(_HOST_B) == _IP_B
        assert _resolved_ip(_HOST_A) == _IP_A
        assert _resolved_ip(_HOST_B) == _REBOUND_IP
    assert _resolved_ip(_HOST_A) == _REBOUND_IP


def test_dns_pin_ends_when_the_request_fails() -> None:
    msg = "simulated connect failure"
    with pytest.raises(OSError, match=msg), _dns_pin(_HOST_A, _IP_A):
        raise OSError(msg)
    assert _resolved_ip(_HOST_A) == _REBOUND_IP


@pytest.mark.parametrize("second_host", [_HOST_B, _HOST_A])
def test_dns_pin_survives_the_end_of_an_overlapping_download(second_host: str) -> None:
    first_inside = threading.Event()
    second_inside = threading.Event()
    first_done = threading.Event()

    def first() -> str:
        with _dns_pin(_HOST_A, _IP_A):
            first_inside.set()
            assert second_inside.wait(timeout=5)
            resolved = _resolved_ip(_HOST_A)
        first_done.set()
        return resolved

    def second() -> str:
        assert first_inside.wait(timeout=5)
        with _dns_pin(second_host, _IP_B):
            second_inside.set()
            assert first_done.wait(timeout=5)
            return _resolved_ip(second_host)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_result = pool.submit(first)
        second_result = pool.submit(second)
        assert second_result.result(timeout=10) == _IP_B
        assert first_result.result(timeout=10) == _IP_A

    assert _resolved_ip(_HOST_A) == _REBOUND_IP
    assert _resolved_ip(_HOST_B) == _REBOUND_IP


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the address of each connection attempt, and refuse it."""
    attempts: list[str] = []

    def connect(_self: socket.socket, address: tuple) -> None:
        attempts.append(address[0])
        raise ConnectionRefusedError

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")
    return attempts


@pytest.mark.parametrize(
    "url",
    [
        "http://tracker.example/a.torrent",
        "http://Tracker.Example/a.torrent",
        "http://bücher.example/a.torrent",
        "http://tr%61cker.example/a.torrent",
    ],
)
def test_download_connects_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch, connections: list[str], url: str
) -> None:
    lookups: list[str] = []

    def rebinding_dns(host: str, port: object, *_args: object) -> list[tuple]:
        if _is_ip_literal(host):
            ip = host
        else:
            ip = _REBOUND_IP if lookups else _IP_A
            lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    monkeypatch.setattr(_socket, "getaddrinfo", rebinding_dns)

    with pytest.raises(OSError, match=r"."):
        _guarded_fetch_torrent_bytes(url, timeout=1)

    assert connections == [_IP_A]


def test_download_checks_the_host_that_the_client_connects_to(
    monkeypatch: pytest.MonkeyPatch, connections: list[str]
) -> None:
    """``urlparse`` reads a name here, but ``requests`` stops at the backslash."""

    def public_dns(host: str, port: object, *_args: object) -> list[tuple]:
        ip = host if _is_ip_literal(host) else _IP_A
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    monkeypatch.setattr(_socket, "getaddrinfo", public_dns)

    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent_bytes(
            "http://127.0.0.1\\.tracker.example/a.torrent", timeout=1
        )

    assert connections == []
