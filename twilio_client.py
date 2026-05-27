"""
Twilio client wrapper for the SMS Capture feature.

Reads TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER, and
TWILIO_VERIFY_SERVICE_SID from environment. Fails closed (raises) if
any function that needs credentials is called while those credentials
are unset.

Full design lives in SMS_CAPTURE.md.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

import requests
from twilio.base.exceptions import TwilioRestException  # noqa: F401  re-export
from twilio.request_validator import RequestValidator
from twilio.rest import Client as TwilioClient

logger = logging.getLogger(__name__)

MEDIA_STORE_DIR = Path("/var/data/sms_media")

_client_singleton: Optional[TwilioClient] = None


def _env(name: str) -> Optional[str]:
    val = os.environ.get(name)
    return val.strip() if val else None


def _require_env(name: str) -> str:
    val = _env(name)
    if not val:
        raise RuntimeError(
            f"{name} env var is not set; cannot use Twilio client"
        )
    return val


def _client() -> TwilioClient:
    global _client_singleton
    if _client_singleton is None:
        sid = _require_env("TWILIO_ACCOUNT_SID")
        token = _require_env("TWILIO_AUTH_TOKEN")
        _client_singleton = TwilioClient(sid, token)
    return _client_singleton


def _reset_client_for_tests() -> None:
    global _client_singleton
    _client_singleton = None


def from_number() -> str:
    """The dedicated DailyNest Twilio number used for outbound messages."""
    return _require_env("TWILIO_PHONE_NUMBER")


# ---------- Webhook signature verification ----------------------------------

def verify_signature(url: str, params: Dict[str, Any], signature: str) -> bool:
    """
    Verify that an inbound webhook request came from Twilio. Fail-closed:
    returns False if TWILIO_AUTH_TOKEN is unset, never raises.
    """
    token = _env("TWILIO_AUTH_TOKEN")
    if not token:
        logger.warning(
            "verify_signature called but TWILIO_AUTH_TOKEN is unset; rejecting"
        )
        return False
    validator = RequestValidator(token)
    return validator.validate(url, params, signature)


# ---------- Outbound SMS / MMS ----------------------------------------------

def send_sms(
    to_phone: str,
    body: str,
    media_url: Optional[str] = None,
) -> str:
    """
    Send an SMS to to_phone. If media_url is given the message goes out as
    MMS. Returns the Twilio message SID.
    """
    kwargs: Dict[str, Any] = {
        "to": to_phone,
        "from_": from_number(),
        "body": body,
    }
    if media_url:
        kwargs["media_url"] = [media_url]
    msg = _client().messages.create(**kwargs)
    logger.info(
        "Sent SMS to=%s sid=%s body_len=%d media=%s",
        to_phone, msg.sid, len(body), bool(media_url),
    )
    return msg.sid


# ---------- Twilio Verify (per-user phone confirmation) ---------------------

def _verify_service_sid() -> str:
    return _require_env("TWILIO_VERIFY_SERVICE_SID")


def start_phone_verification(to_phone: str, channel: str = "sms") -> str:
    """
    Send a verification code to to_phone via the Verify service. Returns
    the verification SID with status 'pending'.
    """
    v = (
        _client()
        .verify.v2.services(_verify_service_sid())
        .verifications.create(to=to_phone, channel=channel)
    )
    logger.info("Started phone verification to=%s sid=%s", to_phone, v.sid)
    return v.sid


def check_phone_verification(to_phone: str, code: str) -> bool:
    """
    Confirm a code submitted by the user. Returns True iff Twilio Verify
    reports the code as 'approved'.
    """
    check = (
        _client()
        .verify.v2.services(_verify_service_sid())
        .verification_checks.create(to=to_phone, code=code)
    )
    return check.status == "approved"


# ---------- MMS media download ----------------------------------------------

_MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/heic": "heic",
    "image/webp": "webp",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/amr": "amr",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "application/pdf": "pdf",
}


def download_media(media_url: str, message_sid: str, index: int = 0) -> Path:
    """
    Pull an MMS media item from Twilio and persist it under
    /var/data/sms_media/{sid}_{index}.{ext} so we still have a copy after
    Twilio's ~7-day retention window expires. Returns the local path.

    The media endpoint requires Twilio basic auth (Account SID + Auth Token).
    """
    sid = _require_env("TWILIO_ACCOUNT_SID")
    token = _require_env("TWILIO_AUTH_TOKEN")
    MEDIA_STORE_DIR.mkdir(parents=True, exist_ok=True)

    resp = requests.get(
        media_url,
        auth=(sid, token),
        timeout=30,
        allow_redirects=True,
    )
    resp.raise_for_status()

    ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
    ext = _MIME_TO_EXT.get(ctype, "bin")
    out_path = MEDIA_STORE_DIR / f"{message_sid}_{index}.{ext}"
    out_path.write_bytes(resp.content)
    logger.info(
        "Downloaded media sid=%s idx=%d type=%s size=%d -> %s",
        message_sid, index, ctype, len(resp.content), out_path,
    )
    return out_path
