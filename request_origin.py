"""Same-origin check for form posts (CSRF guard).

Browsers always send an Origin header on a cross-site POST. A POST whose
Origin (or, failing that, Referer) names another website is refused. A POST
with neither header comes from a non-browser client and is allowed.

Kill switch: env SAME_ORIGIN_FORMS, read at call time, unset = ON,
0/false/no/off = off. SUNSET: permanent safety rule; retire the switch after
two clean weeks with no real form refused in the logs.
"""
import os
from urllib.parse import urlparse

UNSAFE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')
OWN_HOSTS = ('dailynest.io', 'www.dailynest.io', 'join.dailynest.io')

# Paths called by providers, mail clients or crons, never by a browser form.
EXEMPT_EXACT = ('/billing/webhook', '/email/inbound', '/sms/inbound', '/health')
EXEMPT_PREFIXES = ('/webhooks/', '/unsubscribe', '/admin/')

REFUSAL_TEXT = ("This form came from another website, so we didn't accept it. "
                "Go back to dailynest.io and try again.")


def enabled() -> bool:
    v = (os.environ.get('SAME_ORIGIN_FORMS') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def is_exempt_path(path: str) -> bool:
    path = path or ''
    return path in EXEMPT_EXACT or path.startswith(EXEMPT_PREFIXES)


def _host_of(value):
    """Lowercased host (no port) of an Origin/Referer value, or None."""
    try:
        return (urlparse(value).hostname or '').lower() or None
    except Exception:
        return None


def _bare_host(request_host) -> str:
    h = (request_host or '').strip().lower()
    if h.startswith('['):  # IPv6 literal
        return h.split(']')[0].lstrip('[')
    return h.split(':')[0]


def origin_hosts(headers):
    """(origin_host, referer_host) for logging; '-' when absent/unreadable."""
    o = (headers.get('Origin') or '').strip()
    r = (headers.get('Referer') or '').strip()
    return (_host_of(o) or '-'), (_host_of(r) or '-')


def request_is_same_site(headers, request_host, method='POST'):
    """-> (allowed, reason). Pure; no flag or path logic."""
    if (method or '').upper() not in UNSAFE_METHODS:
        return True, 'safe_method'
    allowed = {_bare_host(request_host), *OWN_HOSTS}
    allowed.discard('')
    origin = (headers.get('Origin') or '').strip()
    if origin:
        if origin.lower() == 'null':
            return False, 'origin_null'
        host = _host_of(origin)
        if host and host in allowed:
            return True, 'origin_ok'
        return False, 'origin_foreign'
    referer = (headers.get('Referer') or '').strip()
    if referer:
        host = _host_of(referer)
        if host and host in allowed:
            return True, 'referer_ok'
        return False, 'referer_foreign'
    return True, 'no_headers'


def positively_same_site(headers, request_host, method='POST') -> bool:
    """Stricter than the guard: Origin or Referer must be present AND allowed.
    Used before stashing a form for replay after sign-in."""
    if not (headers.get('Origin') or '').strip() and \
            not (headers.get('Referer') or '').strip():
        return False
    return request_is_same_site(headers, request_host, method)[0]
