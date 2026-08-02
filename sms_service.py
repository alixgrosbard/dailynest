"""
SMS service for DailyNest — the "right-moment text" channel.

Thin wrapper over Twilio's REST API using `requests` + HTTP basic auth (no
Twilio SDK, to keep dependencies minimal). Everything that SENDS is dark
behind the master flag SMS_ENABLED (default OFF, read at call time) so a
Render env-var flip toggles it with no redeploy.

Design rules (mirrors email_service conventions):
  - Credentials come from env only: TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN.
    They are NEVER printed or logged. HTTP basic auth passes them to Twilio
    over TLS; nothing echoes them back.
  - send_sms fails OPEN as a no-op: any guard trip (flag off, opt-out, quiet
    hours, missing creds) returns a structured skip result and NEVER raises
    into the caller. Real send errors are caught and logged, not raised.
  - Quiet hours 21:00–07:59 in the recipient's local timezone → skip.
  - Only the last 4 phone digits + a 40-char body preview are ever logged.
"""

import os
import requests

try:
    import pytz
except Exception:  # pragma: no cover - pytz is a hard dep elsewhere
    pytz = None


TWILIO_API_BASE = 'https://api.twilio.com/2010-04-01'
# Toll-free verification lives on the Messaging (v1) API, not the 2010 API.
TWILIO_MESSAGING_BASE = 'https://messaging.twilio.com/v1'
TWILIO_PRICING_TOLLFREE_MONTHLY = '~$2/mo'

QUIET_START_HOUR = 21   # 21:00 (9pm) inclusive
QUIET_END_HOUR = 8      # up to 07:59; 08:00 is allowed

# Sent once when a user opts in via the web form (CTIA best practice:
# confirm the opt-in on the phone itself, with program name, frequency
# disclosure, rates, HELP/STOP). Kept to one segment.
# Aligned with the onboarding copy 2026-07-28. Two things were wrong with
# the original: it still promised "Most nights, nothing" (founder killed
# that 2026-07-14 — school-year volume will grow, don't promise scarcity),
# and it only taught the OUTBOUND half even though texting reminders in has
# been live for weeks. Teaches both directions by example, with photos
# named as beta so a miss reads as expected rather than broken. Two
# segments is fine for a one-time welcome; nightly texts stay one.
OPT_IN_CONFIRMATION_BODY = (
    "DailyNest: You're in. We'll text you the night before your kid needs "
    "something. You can text us back too: try \"return library books "
    "Friday\" and it lands in your digest. Photos of flyers are in beta. "
    "Msg & data rates may apply. Reply STOP to opt out.")


# ---------------------------------------------------------------------------
# Flag + credential helpers (all read at call time)
# ---------------------------------------------------------------------------

def sms_enabled() -> bool:
    """Master send flag. Default OFF. Read at call time so a Render env flip
    takes effect on the next call with no redeploy."""
    return str(os.environ.get('SMS_ENABLED', '')).strip().lower() in (
        '1', 'true', 'yes', 'on')


def _creds():
    """Return (account_sid, auth_token) from env, or (None, None) if unset.
    Never logs the values."""
    sid = os.environ.get('TWILIO_ACCOUNT_SID')
    token = os.environ.get('TWILIO_AUTH_TOKEN')
    if not sid or not token:
        return None, None
    return sid, token


def _from_number() -> str:
    return (os.environ.get('TWILIO_PHONE_NUMBER') or '').strip()


def _phone_last4(phone: str) -> str:
    digits = ''.join(c for c in (phone or '') if c.isdigit())
    return digits[-4:] if digits else ''


def _is_e164(phone: str) -> bool:
    """Loose E.164 validation: leading '+', 8–15 digits after."""
    p = (phone or '').strip()
    if not p.startswith('+'):
        return False
    rest = p[1:]
    return rest.isdigit() and 8 <= len(rest) <= 15


def normalize_us_phone(raw: str) -> str:
    """Best-effort US phone -> E.164 (+1XXXXXXXXXX). Accepts common user
    formats ('(205) 390-7434', '205-390-7434', '2053907434', '+12053907434').
    Returns '' if it can't produce a valid E.164 US number. Used to sanitize
    the settings opt-in form input before persisting."""
    raw = (raw or '').strip()
    if not raw:
        return ''
    # Preserve an explicit non-US country code the user typed.
    if raw.startswith('+') and not raw.startswith('+1'):
        return raw if _is_e164(raw) else ''
    digits = ''.join(c for c in raw if c.isdigit())
    if len(digits) == 11 and digits.startswith('1'):
        digits = digits[1:]
    if len(digits) != 10:
        return ''
    candidate = '+1' + digits
    return candidate if _is_e164(candidate) else ''


# ---------------------------------------------------------------------------
# Quiet hours
# ---------------------------------------------------------------------------

def _in_quiet_hours(tz_name: str = None, now=None) -> bool:
    """True if the current local time is inside 21:00–07:59.

    tz_name defaults to America/New_York (the founder-pilot timezone). If
    pytz is unavailable or the tz is bad, we fail toward NOT quiet so a
    legitimate send isn't silently swallowed — the flag + opt-out guards
    already bound the blast radius."""
    try:
        if now is None:
            if pytz is None:
                return False
            tz = pytz.timezone(tz_name or 'America/New_York')
            now = _dt_now(tz)
        hour = now.hour
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] quiet-hours check failed, treating as awake: {e}")
        return False
    # Quiet if hour >= 21 OR hour < 8.
    return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR


def _dt_now(tz):
    import datetime
    return datetime.datetime.now(tz)


# ---------------------------------------------------------------------------
# Send
# ---------------------------------------------------------------------------

def send_sms(to: str, body: str, db=None, user_tz: str = 'America/New_York',
             force: bool = False, timeout: int = 30) -> dict:
    """Send one SMS via Twilio. NEVER raises into the caller.

    Guards, in order (each returns a {'sent': False, 'skipped': <reason>} dict):
      1. SMS_ENABLED off              -> 'flag_off'
      2. missing/invalid E.164 `to`   -> 'bad_number'
      3. per-phone opt-out (db)       -> 'opted_out'
      4. quiet hours (unless force)   -> 'quiet_hours'
      5. missing creds / from number  -> 'no_creds' / 'no_from_number'

    On a real send failure Twilio returns non-2xx; we log and return
    {'sent': False, 'skipped': 'send_error', 'status_code': ...} rather
    than raising.

    `force=True` bypasses quiet hours only (used by the explicit admin test
    send). It does NOT bypass the flag, opt-out, or credential guards.

    `timeout` is the Twilio HTTP timeout. Callers that run INSIDE a request
    thread should shorten it: the service runs one gunicorn sync worker, so
    every second spent here is a second the whole site is unavailable.
    """
    result = {'sent': False}

    if not sms_enabled():
        result['skipped'] = 'flag_off'
        _safe_log(db, 'outbound', to, body, 'skipped:flag_off')
        return result

    if not _is_e164(to):
        result['skipped'] = 'bad_number'
        _safe_log(db, 'outbound', to, body, 'skipped:bad_number')
        return result

    if db is not None:
        try:
            if db.is_phone_opted_out(to):
                result['skipped'] = 'opted_out'
                _safe_log(db, 'outbound', to, body, 'skipped:opted_out')
                return result
        except Exception as e:                        # noqa: BLE001
            # Fail-closed on opt-out: if we can't confirm consent, don't send.
            print(f"[sms] opt-out lookup errored, skipping send: {e}")
            result['skipped'] = 'opted_out'
            return result

    if not force and _in_quiet_hours(user_tz):
        result['skipped'] = 'quiet_hours'
        _safe_log(db, 'outbound', to, body, 'skipped:quiet_hours')
        return result

    sid, token = _creds()
    if not sid or not token:
        result['skipped'] = 'no_creds'
        _safe_log(db, 'outbound', to, body, 'skipped:no_creds')
        return result

    from_number = _from_number()
    if not from_number:
        result['skipped'] = 'no_from_number'
        _safe_log(db, 'outbound', to, body, 'skipped:no_from_number')
        return result

    try:
        resp = requests.post(
            f"{TWILIO_API_BASE}/Accounts/{sid}/Messages.json",
            auth=(sid, token),
            data={'To': to, 'From': from_number, 'Body': body},
            timeout=timeout,
        )
        if resp.status_code in (200, 201):
            try:
                sid_msg = resp.json().get('sid', '')
            except Exception:
                sid_msg = ''
            result['sent'] = True
            result['message_sid'] = sid_msg
            _safe_log(db, 'outbound', to, body, 'sent')
            print(f"[sms] sent to ...{_phone_last4(to)} (sid ok)")
            return result
        # Non-2xx: log the code (NOT the body — Twilio error bodies can echo
        # request params) and return a skip, never raise.
        result['skipped'] = 'send_error'
        result['status_code'] = resp.status_code
        _safe_log(db, 'outbound', to, body, f'error:{resp.status_code}')
        print(f"[sms] send failed to ...{_phone_last4(to)}: HTTP {resp.status_code}")
        return result
    except Exception as e:                            # noqa: BLE001
        result['skipped'] = 'send_error'
        _safe_log(db, 'outbound', to, body, 'error:exception')
        print(f"[sms] send raised (swallowed) to ...{_phone_last4(to)}: {type(e).__name__}")
        return result


def _safe_log(db, direction, phone, body, status):
    if db is None:
        return
    try:
        db.log_sms(direction=direction, phone=phone, body=body, status=status)
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] log helper failed (non-fatal): {e}")


# ---------------------------------------------------------------------------
# Account status
# ---------------------------------------------------------------------------

def account_status() -> dict:
    """Validate creds against the API and return balance + owned numbers.

    Returns {'ok': bool, 'error': str|None, 'balance': ..., 'numbers': [...],
    'account_sid_last4': ...}. Never raises; never echoes the full SID or the
    auth token."""
    sid, token = _creds()
    if not sid or not token:
        return {'ok': False, 'error': 'no_creds', 'numbers': []}

    out = {'ok': False, 'error': None, 'balance': None, 'currency': None,
           'numbers': [], 'account_sid_last4': sid[-4:]}
    try:
        bal = requests.get(
            f"{TWILIO_API_BASE}/Accounts/{sid}/Balance.json",
            auth=(sid, token), timeout=30)
        if bal.status_code == 200:
            data = bal.json()
            out['balance'] = data.get('balance')
            out['currency'] = data.get('currency')
        elif bal.status_code in (401, 403):
            out['error'] = 'auth_failed'
            return out
    except Exception as e:                            # noqa: BLE001
        out['error'] = 'balance_request_failed'
        print(f"[sms] balance request failed: {type(e).__name__}")

    try:
        nums = requests.get(
            f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers.json",
            auth=(sid, token), timeout=30)
        if nums.status_code == 200:
            for n in nums.json().get('incoming_phone_numbers', []):
                out['numbers'].append({
                    'phone_number': n.get('phone_number'),
                    'friendly_name': n.get('friendly_name'),
                    'sms_enabled': (n.get('capabilities') or {}).get('sms'),
                    # MMS capability decides whether a texted PHOTO can even
                    # reach us: without it Twilio delivers the message with
                    # NumMedia=0 and the photo is simply gone, which looks
                    # exactly like a fetch or OCR failure downstream
                    # (2026-07-26 diagnosis of the repeated capture failures).
                    'mms_enabled': (n.get('capabilities') or {}).get('mms'),
                    # PN sid is required by /admin/sms/release; a number's sid
                    # is not a secret (it's useless without the auth token).
                    'sid': n.get('sid'),
                })
            out['ok'] = out['error'] is None
        elif nums.status_code in (401, 403):
            out['error'] = 'auth_failed'
    except Exception as e:                            # noqa: BLE001
        out['error'] = out['error'] or 'numbers_request_failed'
        print(f"[sms] numbers request failed: {type(e).__name__}")

    return out


def list_owned_numbers() -> list:
    """Just the owned E.164 numbers, or [] on any error."""
    st = account_status()
    return [n.get('phone_number') for n in st.get('numbers', [])
            if n.get('phone_number')]


# US toll-free area codes (NANP toll-free SAC list).
TOLL_FREE_AREA_CODES = {'800', '833', '844', '855', '866', '877', '888'}


def is_toll_free(phone: str) -> bool:
    """True if a US E.164 number (+1AAANXXXXXX) has a toll-free area code."""
    digits = ''.join(c for c in (phone or '') if c.isdigit())
    # Strip US country code if present (11 digits starting with 1).
    if len(digits) == 11 and digits.startswith('1'):
        digits = digits[1:]
    if len(digits) != 10:
        return False
    return digits[:3] in TOLL_FREE_AREA_CODES


def list_owned_toll_free_numbers() -> list:
    """Owned E.164 numbers that are toll-free, or [] on any error."""
    return [n for n in list_owned_numbers() if is_toll_free(n)]


# ---------------------------------------------------------------------------
# Buy a toll-free number (ONE, founder-authorized)
# ---------------------------------------------------------------------------

def buy_toll_free_number(execute: bool = False) -> dict:
    """Search available US toll-free numbers and, if execute=True, purchase ONE.

    Money guard: REFUSES only if the account already owns a TOLL-FREE number
    (the founder authorized exactly one toll-free). A leftover local number
    does NOT block the buy, so the toll-free purchase can proceed even if the
    local-number release is still sequencing. Dry-run (execute=False) returns
    the candidate it WOULD buy without spending. Never raises.
    """
    sid, token = _creds()
    if not sid or not token:
        return {'ok': False, 'error': 'no_creds'}

    # Refuse only if a TOLL-FREE is already owned — one-toll-free ceiling.
    # A local number owned in parallel is allowed (release is a separate step).
    owned_tf = list_owned_toll_free_numbers()
    if owned_tf:
        return {'ok': False, 'error': 'toll_free_already_owned',
                'owned_toll_free': owned_tf,
                'note': 'Refusing to buy: account already owns a toll-free number.'}

    # Find an available US toll-free number.
    try:
        avail = requests.get(
            f"{TWILIO_API_BASE}/Accounts/{sid}/AvailablePhoneNumbers/US/TollFree.json",
            auth=(sid, token), params={'SmsEnabled': 'true', 'PageSize': 5},
            timeout=30)
        if avail.status_code != 200:
            return {'ok': False, 'error': f'search_failed_{avail.status_code}'}
        candidates = avail.json().get('available_phone_numbers', [])
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] toll-free search failed: {type(e).__name__}")
        return {'ok': False, 'error': 'search_exception'}

    if not candidates:
        return {'ok': False, 'error': 'no_numbers_available'}

    pick = candidates[0].get('phone_number')

    if not execute:
        return {'ok': True, 'dry_run': True, 'would_buy': pick,
                'monthly_cost': TWILIO_PRICING_TOLLFREE_MONTHLY,
                'candidates': [c.get('phone_number') for c in candidates]}

    # Purchase the one candidate.
    try:
        buy = requests.post(
            f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers.json",
            auth=(sid, token), data={'PhoneNumber': pick}, timeout=30)
        if buy.status_code in (200, 201):
            bought = buy.json().get('phone_number', pick)
            print(f"[sms] purchased toll-free number ending ...{_phone_last4(bought)}")
            return {'ok': True, 'purchased': bought,
                    'monthly_cost': TWILIO_PRICING_TOLLFREE_MONTHLY,
                    'note': 'Set TWILIO_PHONE_NUMBER to this value in Render.'}
        return {'ok': False, 'error': f'purchase_failed_{buy.status_code}',
                'attempted': pick}
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] purchase raised: {type(e).__name__}")
        return {'ok': False, 'error': 'purchase_exception', 'attempted': pick}


def release_number(number_sid: str, execute: bool = False) -> dict:
    """Release (DELETE) an owned Incoming Phone Number by its SID.

    Used to drop the founder's legacy local number so we go toll-free-only.

    Guards:
      - number_sid is REQUIRED (no release-all).
      - REFUSES to release the number matching the configured
        TWILIO_PHONE_NUMBER env (can't release the live number).
      - Dry-run (execute=False) resolves + returns the phone_number +
        friendly_name it WOULD release, without deleting.

    Never raises. On execute, logs to sms_log via the caller (the endpoint
    owns the db handle); this function returns the released number so the
    endpoint can record it.
    """
    number_sid = (number_sid or '').strip()
    if not number_sid:
        return {'ok': False, 'error': 'sid_required',
                'note': 'Pass the specific PNxxxx sid; release-all is not allowed.'}

    sid, token = _creds()
    if not sid or not token:
        return {'ok': False, 'error': 'no_creds'}

    # Resolve the number behind this sid (for the live-number guard + a
    # human-readable dry-run).
    target_number = None
    friendly = None
    try:
        resp = requests.get(
            f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers/{number_sid}.json",
            auth=(sid, token), timeout=30)
        if resp.status_code == 200:
            body = resp.json()
            target_number = body.get('phone_number')
            friendly = body.get('friendly_name')
        elif resp.status_code == 404:
            return {'ok': False, 'error': 'sid_not_found', 'sid': number_sid}
        else:
            return {'ok': False, 'error': f'lookup_failed_{resp.status_code}',
                    'sid': number_sid}
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] release lookup raised: {type(e).__name__}")
        return {'ok': False, 'error': 'lookup_exception', 'sid': number_sid}

    # Live-number guard: never release the configured send-from number.
    configured = _from_number()
    if configured and target_number and target_number == configured:
        return {'ok': False, 'error': 'is_live_number',
                'sid': number_sid, 'phone_number': target_number,
                'note': 'Refusing to release the configured TWILIO_PHONE_NUMBER.'}

    if not execute:
        return {'ok': True, 'dry_run': True, 'sid': number_sid,
                'would_release': target_number, 'friendly_name': friendly,
                'note': 'Pass execute=1 to actually release this number.'}

    try:
        dele = requests.delete(
            f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers/{number_sid}.json",
            auth=(sid, token), timeout=30)
        if dele.status_code in (200, 204):
            print(f"[sms] released number ending ...{_phone_last4(target_number or '')}")
            return {'ok': True, 'released': target_number, 'sid': number_sid,
                    'friendly_name': friendly}
        return {'ok': False, 'error': f'release_failed_{dele.status_code}',
                'sid': number_sid, 'phone_number': target_number}
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] release raised: {type(e).__name__}")
        return {'ok': False, 'error': 'release_exception', 'sid': number_sid}


# ---------------------------------------------------------------------------
# Toll-free verification submission
# ---------------------------------------------------------------------------

VERIFICATION_SAMPLE_MESSAGES = [
    ("DailyNest: Lay out Lucie's team jersey tonight - Favorite Team Day at "
     "camp tomorrow. Reply STOP to opt out."),
    ("DailyNest: Permission slip for the aquarium trip is due Friday. Reply "
     "STOP to opt out."),
]


def verification_payload(from_number: str = None) -> dict:
    """The exact Toll-Free Verification payload we'd submit — surfaced by the
    dry-run so the founder can review before we spend the (multi-day) carrier
    review. business + use-case + opt-in fields are pre-filled per the brief."""
    return {
        'BusinessName': 'DailyNest',
        'BusinessWebsite': 'https://dailynest.io',
        'UseCaseCategory': 'transactional',
        'UseCaseSummary': (
            'Transactional parenting reminders to opted-in subscribers: '
            'time-sensitive nudges (permission slips, spirit days, camp '
            'logistics) derived from the parent\'s own school/activity email.'),
        'ProductionMessageSample': VERIFICATION_SAMPLE_MESSAGES[0],
        'OptInType': 'WEB_FORM',
        # Carriers require proof of the opt-in flow. SMS_OPT_IN_IMAGE_URL points
        # at the hosted screenshot of the settings opt-in form (the founder
        # screenshots the /settings?sms_preview=1 page on her phone and we host
        # it). Falls back to the static placeholder path so the field is never
        # empty (error 22207 = optInImageUrls required).
        'OptInImageUrls': [
            os.environ.get('SMS_OPT_IN_IMAGE_URL',
                           'https://dailynest.io/static/sms-opt-in.png')
        ],
        'MessageVolume': '10',   # low
        # Address comes from the submit call (query params) or SMS_BUSINESS_*
        # env vars — never hardcoded here (founder home address stays out of git).
        'BusinessStreetAddress': os.environ.get('SMS_BUSINESS_STREET', ''),
        'BusinessCity': os.environ.get('SMS_BUSINESS_CITY', ''),
        'BusinessStateProvinceRegion': os.environ.get('SMS_BUSINESS_STATE', ''),
        'BusinessPostalCode': os.environ.get('SMS_BUSINESS_ZIP', ''),
        'BusinessCountry': 'US',
        'NotificationEmail': os.environ.get('NOTIFY_EMAIL', 'alixgrosbard@gmail.com'),
        'TollfreePhoneNumberSid': from_number or _from_number() or '(set TWILIO_PHONE_NUMBER first)',
        'sample_messages': VERIFICATION_SAMPLE_MESSAGES,
        'opt_in_description': (
            'Subscribers opt in via the web form at dailynest.io when they '
            'add a phone number to their DailyNest account.'),
    }


def build_verification_json(payload: dict, number_sid: str) -> dict:
    """The wire shape for Twilio Tollfree Verifications v1. Empirically (live
    errors 2026-07-09): the endpoint reads FORM-ENCODED PascalCase — a
    camelCase JSON body came back 'Missing required parameter BusinessName in
    the post body'. Arrays (UseCaseCategories, OptInImageUrls) are Python
    lists so `requests` form-encodes them as repeated keys. Pure function so
    tests can assert the exact wire shape without an HTTP call."""
    return {
        'BusinessName': payload['BusinessName'],
        'BusinessWebsite': payload['BusinessWebsite'],
        'NotificationEmail': payload['NotificationEmail'],
        # Enum from error 20001; repeated-key array.
        'UseCaseCategories': ['ACCOUNT_NOTIFICATIONS'],
        'UseCaseSummary': payload['UseCaseSummary'],
        'ProductionMessageSample': payload['ProductionMessageSample'],
        'OptInType': payload['OptInType'],
        'OptInImageUrls': list(payload.get('OptInImageUrls') or []),
        'MessageVolume': payload['MessageVolume'],
        'BusinessStreetAddress': payload.get('BusinessStreetAddress', ''),
        'BusinessCity': payload.get('BusinessCity', ''),
        'BusinessStateProvinceRegion':
            payload.get('BusinessStateProvinceRegion', ''),
        'BusinessPostalCode': payload.get('BusinessPostalCode', ''),
        'BusinessCountry': payload.get('BusinessCountry', 'US'),
        'AdditionalInformation': payload.get('opt_in_description', ''),
        'TollfreePhoneNumberSid': number_sid,
        # Entity fields present only when supplied at submit time.
        **{k: payload[k] for k in (
            'BusinessType', 'BusinessRegistrationNumber',
            'BusinessRegistrationAuthority', 'BusinessRegistrationCountry')
           if payload.get(k)},
    }


def _tollfree_number_sid() -> str:
    """Resolve the SID of our owned toll-free number (verification needs the
    SID, not the E.164 string). Returns '' if not found."""
    sid, token = _creds()
    if not sid or not token:
        return ''
    from_number = _from_number()
    if not from_number:
        return ''
    try:
        nums = requests.get(
            f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers.json",
            auth=(sid, token), params={'PhoneNumber': from_number}, timeout=30)
        if nums.status_code == 200:
            for n in nums.json().get('incoming_phone_numbers', []):
                if n.get('phone_number') == from_number:
                    return n.get('sid', '')
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] tollfree sid lookup failed: {type(e).__name__}")
    return ''


def submit_toll_free_verification(execute: bool = False,
                                  address: dict = None,
                                  business: dict = None) -> dict:
    """Submit the Toll-Free Verification. Dry-run (execute=False) returns the
    payload for founder review WITHOUT submitting. `address` (street/city/
    state/zip) overrides the SMS_BUSINESS_* env fallbacks so the founder's
    address can be passed transiently at submit time instead of living
    anywhere. Never raises."""
    sid, token = _creds()
    if not sid or not token:
        return {'ok': False, 'error': 'no_creds'}

    number_sid = _tollfree_number_sid()
    payload = verification_payload(number_sid)
    for k, field in (('street', 'BusinessStreetAddress'),
                     ('city', 'BusinessCity'),
                     ('state', 'BusinessStateProvinceRegion'),
                     ('zip', 'BusinessPostalCode')):
        if address and (address.get(k) or '').strip():
            payload[field] = address[k].strip()
    # Business entity fields (Twilio error: 'Business Type is required; if
    # not SOLE_PROPRIETOR then Business Registration Number/Authority/Country
    # are also required'). Passed transiently at submit time — the EIN and
    # legal name never live in git or env.
    if business:
        for k, field in (('type', 'BusinessType'),
                         ('legal_name', 'BusinessName'),
                         ('reg_number', 'BusinessRegistrationNumber'),
                         ('reg_authority', 'BusinessRegistrationAuthority'),
                         ('reg_country', 'BusinessRegistrationCountry')):
            if (business.get(k) or '').strip():
                payload[field] = business[k].strip()
    if execute and not payload.get('BusinessStreetAddress'):
        return {'ok': False, 'error': 'address_required',
                'note': 'Carriers require a business street address — pass '
                        'street/city/state/zip params or set SMS_BUSINESS_*.'}

    if not execute:
        return {'ok': True, 'dry_run': True, 'payload': payload,
                'json_body': build_verification_json(payload, number_sid),
                'note': ('Review these fields. json_body is the exact camelCase '
                         'JSON we POST. Re-run with execute=1 to submit to '
                         'Twilio (carrier review takes several days).')}

    if not number_sid:
        return {'ok': False, 'error': 'no_tollfree_number',
                'note': 'Buy + set TWILIO_PHONE_NUMBER before verifying.'}

    # Twilio Toll-Free Verification API (Compliance) v1. The endpoint
    # deserializes a JSON body into a Java CreateVerificationRequest — the
    # parse error 'Cannot construct instance of CreateVerificationRequest'
    # on a form-encoded POST was the tell. So we send application/json with
    # camelCase keys, and useCaseCategories / optInImageUrls as ARRAYS.
    body_json = build_verification_json(payload, number_sid)
    try:
        resp = requests.post(
            f"{TWILIO_MESSAGING_BASE}/Tollfree/Verifications",
            auth=(sid, token), data=body_json, timeout=30)
        if resp.status_code in (200, 201):
            try:
                body = resp.json()
            except Exception:
                body = {}
            return {'ok': True, 'submitted': True,
                    'verification_sid': body.get('sid', ''),
                    'status': body.get('status', 'PENDING_REVIEW')}
        # Surface Twilio's actual complaint (no secrets in their error body)
        # so a rejected submit is diagnosable instead of a bare status code.
        return {'ok': False, 'error': f'submit_failed_{resp.status_code}',
                'twilio_says': (resp.text or '')[:400]}
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] verification submit raised: {type(e).__name__}")
        return {'ok': False, 'error': 'submit_exception'}


def resubmit_toll_free_verification(verification_sid: str,
                                    execute: bool = False,
                                    address: dict = None,
                                    business: dict = None,
                                    notification_email: str = '',
                                    extra_info: str = '') -> dict:
    """Edit-and-resubmit a REJECTED verification in place (Twilio prioritizes
    resubmissions that update the existing HHxxxx within 7 days over brand-new
    submissions). Same wire shape as create — form-encoded PascalCase POSTed
    to the instance resource. Dry-run by default. Never raises."""
    verification_sid = (verification_sid or '').strip()
    if not verification_sid.startswith('HH'):
        return {'ok': False, 'error': 'verification_sid_required',
                'note': 'Pass the HHxxxx sid of the rejected verification.'}
    sid, token = _creds()
    if not sid or not token:
        return {'ok': False, 'error': 'no_creds'}

    number_sid = _tollfree_number_sid()
    payload = verification_payload(number_sid)
    for k, field in (('street', 'BusinessStreetAddress'),
                     ('city', 'BusinessCity'),
                     ('state', 'BusinessStateProvinceRegion'),
                     ('zip', 'BusinessPostalCode')):
        if address and (address.get(k) or '').strip():
            payload[field] = address[k].strip()
    if business:
        for k, field in (('type', 'BusinessType'),
                         ('legal_name', 'BusinessName'),
                         ('reg_number', 'BusinessRegistrationNumber'),
                         ('reg_authority', 'BusinessRegistrationAuthority'),
                         ('reg_country', 'BusinessRegistrationCountry')):
            if (business.get(k) or '').strip():
                payload[field] = business[k].strip()
        # Rejection 30484 pairs a legal name with a brand-named website;
        # spell out the DBA relationship so the reviewer can reconcile them.
        legal = (business.get('legal_name') or '').strip()
        if legal and legal.lower() != 'dailynest':
            payload['opt_in_description'] = (
                f"{payload['opt_in_description']} {legal} does business "
                f"as DailyNest (dailynest.io).")
    if (notification_email or '').strip():
        payload['NotificationEmail'] = notification_email.strip()
        # Rejection 30482 checks the business CONTACT email too — a separate
        # field from NotificationEmail (the live 2026-07-10 resubmit echo
        # showed business_contact_email still on the founder's gmail). Keep
        # both on the official domain.
        payload['BusinessContactEmail'] = notification_email.strip()
    # Reviewer-facing free text (e.g. the Delaware SoS verification URL +
    # authentication number so 30484 can be checked against the public
    # record). Appended after the DBA line.
    if (extra_info or '').strip():
        payload['opt_in_description'] = (
            f"{payload['opt_in_description']} {extra_info.strip()}")

    body_form = build_verification_json(payload, number_sid)
    if payload.get('BusinessContactEmail'):
        body_form['BusinessContactEmail'] = payload['BusinessContactEmail']

    if not execute:
        return {'ok': True, 'dry_run': True,
                'resubmit_sid': verification_sid, 'payload': body_form,
                'note': ('Review these fields, then re-run with execute=1. '
                         'This UPDATES the rejected verification in place '
                         'so it lands in the prioritized resubmission '
                         'queue.')}

    if not number_sid:
        return {'ok': False, 'error': 'no_tollfree_number'}
    try:
        resp = requests.post(
            f"{TWILIO_MESSAGING_BASE}/Tollfree/Verifications/"
            f"{verification_sid}",
            auth=(sid, token), data=body_form, timeout=30)
        # 202 Accepted is Twilio's actual success code for this update
        # (learned live 2026-07-10; a 202 was mis-reported as a failure).
        if resp.status_code in (200, 201, 202):
            try:
                body = resp.json()
            except Exception:
                body = {}
            return {'ok': True, 'resubmitted': True,
                    'verification_sid': body.get('sid', verification_sid),
                    'status': body.get('status', 'PENDING_REVIEW')}
        return {'ok': False, 'error': f'resubmit_failed_{resp.status_code}',
                'twilio_says': (resp.text or '')[:400]}
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] verification resubmit raised: {type(e).__name__}")
        return {'ok': False, 'error': 'resubmit_exception'}


def get_toll_free_verification_status() -> dict:
    """Look up the carrier review status of our toll-free verification.

    Finds it by listing account verifications and matching on our owned
    number's SID (via _tollfree_number_sid) rather than storing the
    verification's own sid anywhere — one less thing to keep in sync if the
    number is ever replaced. Never raises."""
    sid, token = _creds()
    if not sid or not token:
        return {'ok': False, 'error': 'no_creds'}
    number_sid = _tollfree_number_sid()
    if not number_sid:
        return {'ok': False, 'error': 'no_tollfree_number'}
    try:
        resp = requests.get(
            f"{TWILIO_MESSAGING_BASE}/Tollfree/Verifications",
            auth=(sid, token), timeout=30)
        if resp.status_code != 200:
            return {'ok': False, 'error': f'list_failed_{resp.status_code}'}
        verifications = resp.json().get('verifications', [])
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] verification status lookup raised: {type(e).__name__}")
        return {'ok': False, 'error': 'list_exception'}

    ours = [v for v in verifications
            if v.get('tollfree_phone_number_sid') == number_sid]
    if not ours:
        return {'ok': True, 'found': False,
                'note': 'No verification found for our toll-free number.'}
    v = ours[0]
    return {
        'ok': True, 'found': True,
        'sid': v.get('sid'),
        'status': v.get('status'),
        'rejection_reason': v.get('rejection_reason'),
        'date_updated': v.get('date_updated'),
    }


# ---------------------------------------------------------------------------
# Inbound webhook signature validation
# ---------------------------------------------------------------------------

def validate_twilio_signature(url: str, params: dict, signature: str) -> bool:
    """Validate an inbound Twilio request signature (X-Twilio-Signature).

    Per Twilio docs: concatenate the full request URL with each POST param
    (sorted by key, appended as key+value with no separators), HMAC-SHA1 with
    the auth token, base64-encode, and compare to the header. Rejects unsigned
    or mismatched requests. Fail-CLOSED: any error or missing token → False.
    """
    if not signature:
        return False
    _, token = _creds()
    if not token:
        return False
    try:
        import hmac
        import hashlib
        import base64
        data = url
        for key in sorted(params.keys()):
            data += key + (params[key] if params[key] is not None else '')
        mac = hmac.new(token.encode('utf-8'), data.encode('utf-8'),
                       hashlib.sha1)
        expected = base64.b64encode(mac.digest()).decode('utf-8')
        return hmac.compare_digest(expected, signature)
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] signature validation errored (rejecting): {type(e).__name__}")
        return False
