"""
Deterministic, tamper-proof referral codes derived from a user's id.

No schema change, no backfill: the code IS the user_id, HMAC-signed and
base64-encoded so it round-trips back to the id at lookup time without a
reverse-lookup table, and can't be forged to steal someone else's referral
credit.
"""
import os
import base64
import hashlib
import hmac

_SECRET = (os.environ.get('SECRET_KEY') or 'dailynest-dev-secret').encode()
_SIG_BYTES = 4


def referral_flow_enabled() -> bool:
    """Global kill switch for the /r/<code> referral flow. Dark by default —
    flip REFERRAL_FLOW_ENABLED=1 in Render once the quality gate is green
    and Alix says go. The pre-existing session-based ?ref= mechanism (used
    by the Mother's Day referral email) is unaffected by this flag."""
    v = (os.environ.get('REFERRAL_FLOW_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def referral_code_for(user_id: str) -> str:
    """Build this user's shareable referral code for /r/<code>."""
    payload = user_id.encode()
    sig = hmac.new(_SECRET, payload, hashlib.sha256).digest()[:_SIG_BYTES]
    return base64.urlsafe_b64encode(payload + sig).decode().rstrip('=')


def user_id_for_referral_code(code: str):
    """Reverse a code back to a user_id. Returns None if malformed or the
    signature doesn't match (tampered or guessed code)."""
    try:
        padded = code + '=' * (-len(code) % 4)
        raw = base64.urlsafe_b64decode(padded.encode())
        payload, sig = raw[:-_SIG_BYTES], raw[-_SIG_BYTES:]
        expected = hmac.new(_SECRET, payload, hashlib.sha256).digest()[:_SIG_BYTES]
        if not hmac.compare_digest(sig, expected):
            return None
        return payload.decode()
    except Exception:
        return None
