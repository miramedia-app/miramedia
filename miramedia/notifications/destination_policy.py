"""Outbound webhook destination policy (pure validation; no network I/O)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlparse

# getaddrinfo-compatible callable for tests.
AddrInfoResolver = Callable[..., list]


class DestinationDenyReason(StrEnum):
    SCHEME = "scheme"
    HOST = "host"
    USERINFO = "userinfo"
    PRIVATE = "private"
    LOOPBACK = "loopback"
    LINK_LOCAL = "link_local"
    MULTICAST = "multicast"
    UNSPECIFIED = "unspecified"
    RESOLVE = "resolve"
    REDIRECT_LIMIT = "redirect_limit"


@dataclass(frozen=True, slots=True)
class DestinationDecision:
    allowed: bool
    reason: DestinationDenyReason | None = None
    detail: str = ""


_MAX_REDIRECTS = 3


def max_webhook_redirects() -> int:
    return _MAX_REDIRECTS


def _is_cgnat(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if not isinstance(addr, ipaddress.IPv4Address):
        return False
    return addr in ipaddress.ip_network("100.64.0.0/10")


# IPv6 ranges that carry an IPv4 address in the last 32 bits and that Python does
# not unwrap: IPv4-compatible, IPv4-translated, and the well-known NAT64 prefix.
_IPV4_SUFFIX_NETWORKS = (
    ipaddress.IPv6Network("::/96"),
    ipaddress.IPv6Network("::ffff:0:0:0/96"),
    ipaddress.IPv6Network("64:ff9b::/96"),
)


def _embedded_ipv4(addr: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if addr.is_unspecified or addr.is_loopback:
        return None
    if any(addr in network for network in _IPV4_SUFFIX_NETWORKS):
        return ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    return addr.ipv4_mapped or addr.sixtofour


def _classify_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private_network: bool,
) -> DestinationDenyReason | None:
    if addr.is_unspecified:
        return DestinationDenyReason.UNSPECIFIED
    if addr.is_multicast:
        return DestinationDenyReason.MULTICAST
    if addr.is_link_local:
        return DestinationDenyReason.LINK_LOCAL
    if addr.is_loopback:
        return None if allow_private_network else DestinationDenyReason.LOOPBACK
    # is_private covers RFC1918 + IPv6 ULA, but not CGNAT or site-local (fec0::/10).
    site_local = isinstance(addr, ipaddress.IPv6Address) and addr.is_site_local
    if addr.is_private or site_local or _is_cgnat(addr):
        return None if allow_private_network else DestinationDenyReason.PRIVATE
    if not addr.is_global:
        return DestinationDenyReason.PRIVATE
    return None


def validate_resolved_address(
    ip_text: str, *, allow_private_network: bool
) -> DestinationDecision:
    try:
        addr = ipaddress.ip_address(ip_text)
    except ValueError:
        return DestinationDecision(False, DestinationDenyReason.RESOLVE, "invalid_ip")
    # An IPv6 form of an IPv4 address follows the rule of that IPv4 address.
    if isinstance(addr, ipaddress.IPv6Address):
        addr = _embedded_ipv4(addr) or addr
    reason = _classify_ip(addr, allow_private_network=allow_private_network)
    if reason is not None:
        return DestinationDecision(False, reason, str(addr))
    return DestinationDecision(True)


def validate_webhook_url(
    url: str,
    *,
    allow_private_network: bool = False,
    allow_insecure_transport: bool = False,
    resolver: AddrInfoResolver | None = None,
) -> DestinationDecision:
    """Validate scheme/host/userinfo and every resolved address.

    ``resolver`` defaults to ``socket.getaddrinfo``. Inject a stub in tests.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return DestinationDecision(False, DestinationDenyReason.HOST, "parse_error")

    allowed_schemes = {"http", "https"} if allow_insecure_transport else {"https"}
    if parsed.scheme not in allowed_schemes:
        return DestinationDecision(False, DestinationDenyReason.SCHEME, parsed.scheme)
    if parsed.username is not None or parsed.password is not None:
        return DestinationDecision(False, DestinationDenyReason.USERINFO)
    hostname = parsed.hostname
    if not hostname:
        return DestinationDecision(False, DestinationDenyReason.HOST, "missing")

    # Literal IP in the URL — classify directly (still deny link-local always).
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = False
    else:
        literal_ip = True
    if literal_ip:
        return validate_resolved_address(
            hostname, allow_private_network=allow_private_network
        )

    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(hostname, parsed.port or None)
    except OSError as exc:
        return DestinationDecision(False, DestinationDenyReason.RESOLVE, str(exc))
    if not infos:
        return DestinationDecision(False, DestinationDenyReason.RESOLVE, "empty")

    for info in infos:
        ip_text = str(info[4][0])
        decision = validate_resolved_address(
            ip_text, allow_private_network=allow_private_network
        )
        if not decision.allowed:
            return decision
    return DestinationDecision(True)


def resolve_webhook_host(
    url: str,
    *,
    allow_private_network: bool = False,
    allow_insecure_transport: bool = False,
    resolver: AddrInfoResolver | None = None,
) -> tuple[str, str]:
    """Validate *url* and return ``(hostname, pinned_ip)`` for DNS pinning."""
    decision = validate_webhook_url(
        url,
        allow_private_network=allow_private_network,
        allow_insecure_transport=allow_insecure_transport,
        resolver=resolver,
    )
    if not decision.allowed:
        msg = f"Webhook destination denied: {decision.reason}"
        raise ValueError(msg)

    parsed = urlparse(url)
    hostname = parsed.hostname
    if not hostname:
        msg = "Webhook URL is missing a hostname"
        raise ValueError(msg)

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        return hostname, hostname

    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(hostname, parsed.port or None)
    except OSError as exc:
        msg = f"Could not resolve webhook host {hostname!r}"
        raise ValueError(msg) from exc

    pinned_ip: str | None = None
    for info in infos:
        ip_text = str(info[4][0])
        addr_decision = validate_resolved_address(
            ip_text, allow_private_network=allow_private_network
        )
        if not addr_decision.allowed:
            msg = (
                f"Blocked resolved address for webhook host {hostname!r}: "
                f"{addr_decision.reason}"
            )
            raise ValueError(msg)
        if pinned_ip is None:
            pinned_ip = ip_text

    if pinned_ip is None:
        msg = f"No addresses resolved for webhook host {hostname!r}"
        raise ValueError(msg)
    return hostname, pinned_ip


def validate_redirect_chain(
    urls: list[str],
    *,
    allow_private_network: bool = False,
    allow_insecure_transport: bool = False,
    resolver: AddrInfoResolver | None = None,
) -> DestinationDecision:
    """Validate an ordered redirect chain including the initial URL.

    Length must be ≤ max_webhook_redirects()+1 (initial + redirects).
    """
    if len(urls) == 0:
        return DestinationDecision(False, DestinationDenyReason.HOST, "empty_chain")
    if len(urls) > _MAX_REDIRECTS + 1:
        return DestinationDecision(
            False, DestinationDenyReason.REDIRECT_LIMIT, str(len(urls))
        )
    for url in urls:
        decision = validate_webhook_url(
            url,
            allow_private_network=allow_private_network,
            allow_insecure_transport=allow_insecure_transport,
            resolver=resolver,
        )
        if not decision.allowed:
            return decision
    return DestinationDecision(True)


class UnsafeTargetError(ValueError):
    """The address of an integration leads to a host that no service uses."""


def check_integration_target(
    target: str, *, resolver: AddrInfoResolver | None = None
) -> None:
    """Refuse an address (URL or host name) that is link-local or multicast.

    An administrator sets these addresses, and the services usually run in the
    private network, so private and loopback addresses are permitted. Link-local
    addresses give access to the metadata service of a cloud host. A name that
    does not resolve passes, because the connection then gives a clear error.
    """
    if "://" in target:
        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https"):
            msg = "Only http and https addresses are permitted"
            raise UnsafeTargetError(msg)
        host = parsed.hostname
    else:
        host = target
    if not host:
        return
    try:
        infos = (resolver or socket.getaddrinfo)(host, None)
    except (OSError, UnicodeError):
        return
    addresses = {str(info[4][0]) for info in infos}
    # A local name can also have a link-local IPv6 address next to a usable one.
    if addresses and not any(
        validate_resolved_address(address, allow_private_network=True).allowed
        for address in addresses
    ):
        msg = f"The address of {host} is link-local or reserved, so it is not permitted"
        raise UnsafeTargetError(msg)
