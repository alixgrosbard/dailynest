"""Shared outbound-fetch guards: is this address one we may connect to?

Links and calendar URLs can come from email (attacker controlled), so a
host is only fetchable when EVERY address it resolves to is globally
routable. Used by school_calendar and link_fetcher.
"""
import ipaddress
import socket


def ip_is_global(ip_str):
    """True only for a globally routable unicast address (v4 or v6)."""
    try:
        ip = ipaddress.ip_address(str(ip_str).split('%', 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, 'ipv4_mapped', None)
    if mapped is not None:
        ip = mapped
    return bool(ip.is_global and not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified))


def resolve_all(host):
    """Every address (v4 and v6) the system resolver gives for host."""
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    out = []
    for info in infos:
        addr = info[4][0]
        if addr not in out:
            out.append(addr)
    return out


def legacy_ip_literal(host):
    """Parse odd numeric hosts (127.1, 0177.0.0.1, 2130706433, 0x7f000001).
    Returns a dotted address string, or None when host is not numeric."""
    try:
        return socket.inet_ntoa(socket.inet_aton(host))
    except (OSError, ValueError, UnicodeError):
        return None
