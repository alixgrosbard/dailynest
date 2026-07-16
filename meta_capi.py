"""
Meta Conversions API (CAPI) — server-side conversion events.

Sends trial-start and paid-convert conversions to Meta directly from the
server so they survive iOS/browser pixel loss. Mirrors the browser pixel in
templates/base.html: same PIXEL_ID, same event names, and an event_id shared
with the browser event so Meta deduplicates the two into one conversion.

Dark by default. When META_CAPI_ACCESS_TOKEN is unset or empty, send_event
logs one line and returns False. Fully fail-open: any error is logged and
swallowed. A CAPI failure must never raise into billing or signup.
"""

import hashlib
import os
import time

import requests

# Matches the fbq('init', ...) id in templates/base.html.
PIXEL_ID = '1418138310069619'

_GRAPH_API_VERSION = 'v21.0'
_REQUEST_TIMEOUT_SECONDS = 5


def _hash_email(email):
    """Normalize (strip + lowercase) and SHA-256 hash an email per Meta's
    user_data spec. Returns None for a falsy email so we omit the field."""
    if not email:
        return None
    normalized = email.strip().lower()
    if not normalized:
        return None
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def send_event(event_name, event_id, email=None, event_source_url=None,
               action_source='website'):
    """POST a single conversion event to the Meta Conversions API.

    Returns True on a 2xx response, False otherwise (including the
    token-unset skip and any exception). Never raises.

    event_id is required for browser/server dedup — pass the same value the
    browser pixel fires with (e.g. the Stripe checkout session id).
    """
    access_token = (os.environ.get('META_CAPI_ACCESS_TOKEN') or '').strip()
    if not access_token:
        print(f"[capi] META_CAPI_ACCESS_TOKEN not set, skipping {event_name}")
        return False

    user_data = {}
    hashed_email = _hash_email(email)
    if hashed_email:
        user_data['em'] = hashed_email

    event = {
        'event_name': event_name,
        'event_time': int(time.time()),
        'event_id': event_id,
        'action_source': action_source,
        'user_data': user_data,
    }
    if event_source_url:
        event['event_source_url'] = event_source_url

    url = (f"https://graph.facebook.com/{_GRAPH_API_VERSION}/"
           f"{PIXEL_ID}/events")
    try:
        resp = requests.post(
            url,
            params={'access_token': access_token},
            json={'data': [event]},
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
        if 200 <= resp.status_code < 300:
            return True
        print(f"[capi] {event_name} returned HTTP {resp.status_code}: "
              f"{resp.text[:300]}")
        return False
    except Exception as e:
        print(f"[capi] {event_name} send failed: {e}")
        return False
