"""FORWARD-IN — customer forwards any email to save@dailynest.io and it runs
through the normal extraction pipeline as if DailyNest had found it in their
inbox. They get a short confirmation reply; items land in their digest with
forwarded provenance.

Ships DARK behind FORWARD_IN_ENABLED (default OFF, read at CALL TIME so a Render
flip takes effect on the next webhook with no redeploy — same idiom as
referral_codes.referral_flow_enabled / link_fetcher._newsletter_link_follow_enabled).

The web route (web_server.py POST /email/inbound) is a thin shell: it verifies
the Svix signature, then hands the parsed payload to process_inbound_payload()
here. Everything unit-testable lives in this module so the tests can drive the
whole path without a live request.

Delivery: Resend inbound delivers an `email.received` webhook signed with Svix
headers (svix-id / svix-timestamp / svix-signature), HMAC-SHA256 base64 of
"{id}.{timestamp}.{payload}" keyed by the whsec_ value in
RESEND_INBOUND_WEBHOOK_SECRET. See docs/handoffs/FORWARD_IN_DNS_SETUP.md for the
dashboard/DNS steps the founder finishes.

Safety posture (mirrors the rest of the pipeline):
  - Fail-CLOSED on auth: any signature/timestamp mismatch -> caller returns 401.
  - Fail-SILENT on sender matching: an unrecognized forwarding address is never
    bounced and never told whether it's a valid customer (last-4 obfuscated in
    logs only). We reply ONLY when processing actually ran for a matched user.
  - Fail-OPEN on processing: an extraction error keeps/logs the forward and still
    sends the honest-miss reply; it never raises back into the webhook (which
    would make Resend retry and pile up).
"""

import os
import re
import json
import uuid
import time
import hmac
import base64
import hashlib


# Max raw body (subject + text/html) we feed the parser, in bytes. Beyond this we
# truncate — a forwarded thread can carry a huge quoted tail that costs tokens
# without adding dates. 50KB comfortably holds a real school/camp email.
MAX_BODY_BYTES = 50 * 1024

# Per-user forwards accepted per local-agnostic 24h window. Over the cap we
# process nothing and reply once so the customer isn't left wondering.
MAX_FORWARDS_PER_DAY = 20

# Provenance prefix on source_email_id for every forwarded item. Also how we
# count today's forwards for the rate limit (processed_emails.email_id LIKE
# 'fwd-%'), and the marker the digest render keys off to show "you forwarded
# this".
FWD_PREFIX = 'fwd-'

# 5-minute tolerance on the Svix timestamp (replay-window guard).
TIMESTAMP_TOLERANCE_SECONDS = 5 * 60


def _undated_event_persist_enabled() -> bool:
    """UNDATED_EVENT_PERSIST (default OFF) — see
    database.undated_event_persist_enabled. Read at call time; fail-open to OFF
    so a bad import can never change what gets persisted."""
    try:
        from database import undated_event_persist_enabled
        return undated_event_persist_enabled()
    except Exception:
        return False


def forward_in_enabled() -> bool:
    """OFF by default. Flip FORWARD_IN_ENABLED=1/true/yes/on in Render once the
    Resend inbound route + DNS + webhook secret are configured and the founder
    is ready to pilot. Read at CALL TIME so the flip needs no redeploy."""
    v = (os.environ.get('FORWARD_IN_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def forward_in_grounding_enabled() -> bool:
    """OFF by default. Flip FORWARD_IN_GROUNDING_ENABLED=1/true/yes/on to give
    forwarded emails the same per-item date-grounding contract the SMS gate and
    the digest-path provenance strip already enforce: a dated item whose date
    isn't grounded in the forwarded text (date_provenance.date_in_source) persists
    UNDATED rather than as a fabricated dated row — the item survives, only the
    unverified date is stripped. Read at CALL TIME so the flip needs no redeploy —
    same idiom as forward_in_enabled / referral_codes.referral_flow_enabled.

    OFF = byte-identical current behavior (parser output persists as-is)."""
    v = (os.environ.get('FORWARD_IN_GROUNDING_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# Signature verification
# ---------------------------------------------------------------------------

def verify_svix_signature(secret: str, svix_id: str, svix_timestamp: str,
                          svix_signature: str, raw_body: bytes,
                          now: float = None) -> bool:
    """Constant-time verification of a Svix-signed Resend inbound webhook.

    Returns True only when a signature entry matches AND the timestamp is within
    TIMESTAMP_TOLERANCE_SECONDS of `now`. Any missing header, malformed secret,
    stale timestamp, or non-match returns False — the caller then rejects 401.

    secret: the whsec_... value. Format is "whsec_<base64 key>"; we strip the
    prefix and base64-decode. If it doesn't decode cleanly we fall back to the
    raw bytes (dev secrets).

    signed content: "{svix_id}.{svix_timestamp}.{raw_body}" — the exact bytes
    Resend/Svix signed. signature header may hold multiple space-separated
    "v1,<base64>" entries (key rotation); any one matching passes.
    """
    if not (secret and svix_id and svix_timestamp and svix_signature):
        return False

    # Timestamp tolerance — reject stale/future-dated deliveries (replay guard).
    if now is None:
        now = time.time()
    try:
        ts = int(str(svix_timestamp).strip())
    except (TypeError, ValueError):
        return False
    if abs(now - ts) > TIMESTAMP_TOLERANCE_SECONDS:
        return False

    key = secret.strip()
    if key.startswith('whsec_'):
        key = key[len('whsec_'):]
    try:
        key_bytes = base64.b64decode(key)
    except Exception:
        key_bytes = key.encode('utf-8')

    if isinstance(raw_body, str):
        raw_body = raw_body.encode('utf-8')
    signed = (str(svix_id).encode('utf-8') + b'.'
              + str(svix_timestamp).encode('utf-8') + b'.'
              + raw_body)
    expected = base64.b64encode(
        hmac.new(key_bytes, signed, hashlib.sha256).digest()).decode('ascii')

    ok = False
    for entry in str(svix_signature).split(' '):
        entry = entry.strip()
        if not entry:
            continue
        # "v1,<base64>" — drop the version prefix if present.
        _, _, sig_b64 = entry.partition(',')
        candidate = (sig_b64 or entry).strip()
        if candidate and hmac.compare_digest(expected, candidate):
            ok = True
            # No early break: keep the compare count independent of position so
            # a non-matching first entry can't be timed against a matching one.
    return ok


# ---------------------------------------------------------------------------
# Payload normalization
# ---------------------------------------------------------------------------

_FWD_PREFIX_RE = re.compile(r'^\s*(fwd?|fw)\s*:\s*', re.IGNORECASE)
_INNER_FROM_RE = re.compile(
    r'^\s*(?:>+\s*)?from:\s*(.+)$', re.IGNORECASE | re.MULTILINE)


def strip_fwd_prefix(subject: str) -> str:
    """Remove one or more leading 'Fwd:' / 'FW:' prefixes from a subject."""
    s = subject or ''
    prev = None
    while s != prev:
        prev = s
        s = _FWD_PREFIX_RE.sub('', s, count=1)
    return s.strip()


def _html_to_text(html: str) -> str:
    """Very light HTML -> text fallback used only when the inbound payload gave
    us HTML but no plaintext. Not a full renderer; the parser tolerates rough
    text. Strips tags + collapses whitespace runs."""
    if not html:
        return ''
    text = re.sub(r'(?is)<(script|style)[^>]*>.*?</\1>', ' ', html)
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)
    text = re.sub(r'(?i)</p>', '\n', text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = (text.replace('&nbsp;', ' ').replace('&amp;', '&')
            .replace('&lt;', '<').replace('&gt;', '>').replace('&#39;', "'")
            .replace('&quot;', '"'))
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def detect_inner_from(body: str):
    """Best-effort: the forwarding wrapper's inner 'From:' line names the ORIGINAL
    sender (e.g. the school), which is far more useful as source_sender than the
    customer who forwarded it. Returns the first 'From:' line's value, or None.
    Deterministic + fail-open (never raises)."""
    if not body:
        return None
    try:
        m = _INNER_FROM_RE.search(body)
        if m:
            val = m.group(1).strip()
            # Guard against a runaway match sucking in the whole line tail.
            return val[:200] or None
    except Exception:
        pass
    return None


def normalize_payload(payload: dict) -> dict:
    """Turn a Resend inbound webhook payload into the fields we need.

    Resend nests the message under payload['data']; we also accept a flat shape
    for tests. Returns a dict with: from_email, subject (Fwd-stripped), body
    (text preferred, HTML->text fallback, truncated to MAX_BODY_BYTES),
    truncated (bool), source_sender (inner From if detectable, else the
    forwarding address).
    """
    data = payload.get('data') if isinstance(payload.get('data'), dict) else payload
    data = data or {}

    raw_from = data.get('from') or data.get('sender') or ''
    from_email = _extract_addr(raw_from)

    subject = strip_fwd_prefix(data.get('subject') or '')

    text = data.get('text') or ''
    html = data.get('html') or ''
    body = text or _html_to_text(html)

    truncated = False
    encoded = (body or '').encode('utf-8')
    if len(encoded) > MAX_BODY_BYTES:
        body = encoded[:MAX_BODY_BYTES].decode('utf-8', errors='ignore')
        truncated = True

    inner_from = detect_inner_from(body)
    source_sender = inner_from or raw_from or from_email

    return {
        'from_email': from_email,
        'raw_from': raw_from,
        'subject': subject,
        'body': body,
        'truncated': truncated,
        'source_sender': source_sender,
    }


_ADDR_RE = re.compile(r'<([^>]+)>')


def _extract_addr(value: str) -> str:
    """Pull the bare address out of a 'Name <a@b.com>' From value, lowercased."""
    if not value:
        return ''
    m = _ADDR_RE.search(value)
    addr = (m.group(1) if m else value).strip().lower()
    return addr


def _obfuscate(email: str) -> str:
    """last-4-only obfuscation for logging an unmatched forwarder (never reveal
    whether an address is a real customer)."""
    e = (email or '').strip()
    if not e:
        return '<empty>'
    return f"***{e[-4:]}" if len(e) >= 4 else '***'


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def process_inbound_payload(payload: dict, db, *,
                            parser_factory=None,
                            send_confirmation=None,
                            log=None) -> dict:
    """Process ONE inbound (already signature-verified) forward.

    Injectable seams keep this testable without network:
      parser_factory(user, db) -> object with .parse_emails([email]) -> dict
      send_confirmation(to_email, kind, detail) -> None   (kind in
          {'added','miss','rate_limited'})
      log(str) -> None

    Returns a compact result dict describing what happened (for the route to log
    / tests to assert). Never raises: an unexpected error is caught, logged, and
    reported as {'status': 'error', ...} with a fail-open honest-miss reply when
    a user was matched.
    """
    log = log or (lambda m: print(f"[forward-in] {m}"))
    result = {'status': None, 'user_id': None, 'events': 0, 'actions': 0,
              'truncated': False, 'replied': False}

    try:
        norm = normalize_payload(payload)
    except Exception as e:
        log(f"payload normalize failed (dropping): {type(e).__name__}: {e}")
        result['status'] = 'bad_payload'
        return result

    result['truncated'] = norm['truncated']
    from_email = norm['from_email']

    # ---- SENDER MATCHING (fail-closed, silent) -------------------------------
    user = None
    try:
        if from_email:
            user = db.get_user_by_email(from_email)
    except Exception as e:
        log(f"sender lookup failed: {type(e).__name__}: {e}")
        user = None

    if not user or not _user_active(user):
        # Never bounce, never reveal validity. last-4 only.
        log(f"no active user for forwarder {_obfuscate(from_email)} — dropped")
        _log_quality(db, None, from_email, 'drop_no_match',
                     {'from4': _obfuscate(from_email)})
        result['status'] = 'no_match'
        return result

    result['user_id'] = user.get('id')

    # Resolve the household state owner so a partner's forward lands in shared
    # state (mirrors _resolve_state_owner_uid in web_server / the dashboard).
    owner_uid = _resolve_state_owner(db, user)

    # ---- RATE LIMIT ----------------------------------------------------------
    try:
        used = _forwards_today(db, owner_uid)
    except Exception as e:
        log(f"rate-count failed for {owner_uid} (fail-open, allowing): "
            f"{type(e).__name__}: {e}")
        used = 0
    if used >= MAX_FORWARDS_PER_DAY:
        log(f"user {owner_uid} hit daily forward limit ({used}) — processing nothing")
        _log_quality(db, owner_uid, user.get('email'), 'rate_limited',
                     {'used': used, 'cap': MAX_FORWARDS_PER_DAY})
        _safe_send(send_confirmation, user.get('email'), 'rate_limited', {},
                   log, result)
        result['status'] = 'rate_limited'
        return result

    # ---- PIPELINE ------------------------------------------------------------
    fwd_id = FWD_PREFIX + uuid.uuid4().hex
    email_for_parser = {
        'id': fwd_id,
        'gmail_id': fwd_id,
        'subject': norm['subject'],
        'body': norm['body'],
        'sender': norm['source_sender'],
        'source_sender': norm['source_sender'],
    }

    try:
        events, actions = ingest_synthetic_email(
            db, user, owner_uid, email_for_parser, fwd_id,
            parser_factory=parser_factory, log=log,
            ground_dates=forward_in_grounding_enabled())
    except Exception as e:
        # Fully fail-open: an extraction/persist error must not raise into the
        # webhook. Mark the forward processed (so it counts + won't reprocess on
        # a Resend retry) and send the honest-miss reply.
        log(f"pipeline error for {owner_uid} (fail-open): {type(e).__name__}: {e}")
        _mark_processed(db, owner_uid, fwd_id, norm['subject'], norm['source_sender'])
        _log_quality(db, owner_uid, user.get('email'), 'error',
                     {'err': f"{type(e).__name__}"})
        _safe_send(send_confirmation, user.get('email'), 'miss', {}, log, result)
        result['status'] = 'error'
        return result

    result['events'] = events
    result['actions'] = actions

    # Mark processed AFTER a successful run so the fwd_id counts toward the daily
    # limit and a duplicate webhook retry short-circuits.
    _mark_processed(db, owner_uid, fwd_id, norm['subject'], norm['source_sender'])
    _log_quality(db, owner_uid, user.get('email'), 'accept',
                 {'events': events, 'actions': actions,
                  'truncated': norm['truncated'], 'fwd_id': fwd_id})

    # ---- CONFIRMATION --------------------------------------------------------
    if events or actions:
        detail = _summarize_extracted(events, actions)
        _safe_send(send_confirmation, user.get('email'), 'added', detail,
                   log, result)
        result['status'] = 'processed'
    else:
        _safe_send(send_confirmation, user.get('email'), 'miss', {}, log, result)
        result['status'] = 'processed_no_items'

    return result


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _user_active(user: dict) -> bool:
    """A user is active unless is_active is explicitly 0/false. (NULL = active,
    matching the app's WHERE (is_active IS NULL OR is_active = 1) idiom.)"""
    v = user.get('is_active')
    if v is None:
        return True
    return bool(v)


def _resolve_state_owner(db, user):
    """The user_id that owns shared household state — the household primary for a
    partner, else the user itself. Mirrors web_server._resolve_state_owner_uid."""
    if not user:
        return None
    uid = user['id']
    try:
        if user.get('role') == 'partner' and user.get('household_id'):
            hh = db.fetch_household(user['household_id'])
            if hh and hh.get('primary_user_id'):
                return hh['primary_user_id']
    except Exception:
        pass
    return uid


def _forwards_today(db, user_id: str) -> int:
    """Count forwards this user accepted in the last 24h, via processed_emails
    rows whose email_id carries the FWD_PREFIX. Uses the module-level DB
    connection helper directly so we don't need a new CRUD method."""
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM processed_emails "
            "WHERE user_id = ? AND email_id LIKE ? "
            "AND processed_at >= datetime('now', '-1 day')",
            (user_id, FWD_PREFIX + '%'))
        row = cur.fetchone()
        return int(row[0]) if row else 0


def _mark_processed(db, user_id, fwd_id, subject, sender):
    try:
        db.mark_email_processed(fwd_id, subject or '', sender or '', user_id)
    except Exception as e:
        print(f"[forward-in] mark_processed skipped (non-fatal): {e}")


def _log_quality(db, user_id, user_email, action, detail_obj):
    """One digest_quality_events row per forward-in outcome (kind='forward_in',
    severity 'info'). Fail-soft."""
    try:
        detail = json.dumps({'action': action, **(detail_obj or {})},
                            separators=(',', ':'))[:900]
    except Exception:
        detail = f'{{"action":"{action}"}}'
    try:
        db.log_quality_event(user_id=user_id, user_email=user_email,
                             kind='forward_in', detail=detail, severity='info')
    except Exception as e:
        print(f"[forward-in] quality log skipped (non-fatal): {e}")


def _safe_send(send_confirmation, to_email, kind, detail, log, result):
    if not send_confirmation:
        return
    try:
        send_confirmation(to_email, kind, detail)
        result['replied'] = True
    except Exception as e:
        log(f"confirmation send failed (non-fatal): {type(e).__name__}: {e}")


def _ground_forwarded_dates(parsed, email_for_parser, received_iso, log=None):
    """Per-item date-grounding for a forwarded email (task: FORWARD_IN_GROUNDING).
    Same contract as the digest-path provenance strip (main.py) and the SMS gate:
    a dated event / schedule_change whose date isn't grounded in the forwarded
    text is STRIPPED to undated (the item survives, only the unverified date goes)
    — never silently dropped. Reuses date_provenance.date_in_source; invents no
    new checker.

    The grounding haystack is subject + body (matches strip_guessed_dates, which
    folds the subject in). `received_iso` anchors proximity: the forward is
    received today, so date_in_source lets a near-term relative/weekday reference
    ("this Friday") ground, while a far-out date with no explicit mention in the
    text (the fabrication class) fails proximity and strips. actions /
    items_to_bring are left untouched (deadlines aren't rendered as fabricated
    calendar dates).

    Mutates `parsed` in place; returns the count stripped. Fail-open: any error
    leaves the payload untouched (the item keeps its date rather than raise)."""
    try:
        import date_provenance as _dp
        subject = email_for_parser.get('subject') or ''
        body = subject + '\n' + (email_for_parser.get('body') or '')
        stripped = 0
        for key in ('events', 'schedule_changes'):
            for item in (parsed.get(key) or []):
                if not isinstance(item, dict):
                    continue
                d = (item.get('date') or item.get('start_time') or '').strip()
                if not d:
                    continue
                if not _dp.date_in_source(d, received_iso, body):
                    item['date'] = ''
                    item['start_time'] = ''
                    item['all_day'] = True
                    item['_date_stripped'] = True   # breadcrumb, matches main.py
                    stripped += 1
        return stripped
    except Exception as e:
        if log:
            log(f"forward-in grounding skipped (non-fatal): {type(e).__name__}: {e}")
        return 0


def ingest_synthetic_email(db, user, owner_uid, email_for_parser, source_id,
                           parser_factory=None, log=None, ground_dates=False):
    """Parse ONE synthetic email (a forward, or an SMS turned into an email
    dict) and persist its events + actions to the household state owner,
    mirroring reparse_emails_for_user's persist loop (past-date skip,
    memory_type coercion, activity normalization, dedup via the add_* methods).
    Returns (events_persisted, actions_persisted).

    This is the ONE shared ingest path. Both /email/inbound (forward-in) and the
    Twilio SMS webhook build an email dict and hand it here, so extraction +
    persistence stay identical across channels. `source_id` is the provenance
    marker used as the fallback source_email_id when the parser doesn't echo
    one back (fwd-<uuid> for forwards, sms-<MessageSid> for texts)."""
    from main import _normalize_activity_type
    from time_utils import today_iso

    user_tz = user.get('timezone') or 'America/New_York'
    today_str = today_iso(user_tz)

    if parser_factory is None:
        parser = _default_parser(db, user, user_tz)
    else:
        parser = parser_factory(user, db)

    parsed = parser.parse_emails([email_for_parser]) or {}

    # Date-grounding gate (forward-in only; caller sets ground_dates). Strip any
    # dated event/schedule_change whose date isn't grounded in the forwarded text
    # -> the item persists UNDATED (survives, routed like a stripped digest item),
    # never silently dropped. Reuses date_provenance.date_in_source. Fail-open.
    # SMS callers never pass ground_dates (they pre-ground upstream), so their
    # behavior stays byte-identical.
    if ground_dates:
        n = _ground_forwarded_dates(parsed, email_for_parser, today_str, log=log)
        if n and log:
            log(f"grounding stripped {n} unverified date(s) src={source_id}")

    # SHADOW (DATE_RESOLVER_SHADOW + 5-friendly allowlist, default OFF): after the
    # incumbent forward-in grounding decides, run the C5 resolver on the SAME
    # events/schedule_changes and LOG disagreements only. NEVER alters the payload.
    # The forward anchor attempts the ORIGINAL send date (inner Date: header)
    # first, falling back to the receipt day — the C5 fix for stale forwards. The
    # whole block is fail-open so it can never break the ingest.
    try:
        import date_resolver as _dr
        import date_provenance as _dp
        _uemail = (user.get('email') if isinstance(user, dict) else '') or ''
        if _dr.shadow_enabled() and _dp.user_in_date_allowlist(_uemail):
            _subject = email_for_parser.get('subject') or ''
            _body = _subject + '\n' + (email_for_parser.get('body') or '')
            _anchor, _anchor_src = _dr.anchor_for_forward(_body, today_str)
            for _key in ('events', 'schedule_changes'):
                for _item in (parsed.get(_key) or []):
                    if not isinstance(_item, dict):
                        continue
                    _inc = 'STRIPPED' if _item.get('_date_stripped') else 'KEPT'
                    _dr.run_shadow(_uemail, [_item], _body, _anchor, [_inc],
                                   context=f'forward/{_anchor_src}',
                                   tz=user_tz)
    except Exception as e:
        if log:
            log(f"date-resolver-shadow skipped (non-fatal): {type(e).__name__}: {e}")

    events_persisted = 0
    for event in parsed.get('events', []):
        try:
            ed = (event.get('date') or '').strip()
            # A grounding-stripped event (date failed date_in_source) carries
            # _date_stripped with an emptied date. It must SURVIVE as an undated
            # pending_events row (start_time='' -> the digest's undated / "Date to
            # confirm" surface), not be dropped by the empty-date skip below. Any
            # OTHER empty-date event (never had a date) still skips as before, and
            # a real past date still skips. OFF path never sets _date_stripped, so
            # this branch is inert and behavior is byte-identical.
            date_stripped = bool(event.get('_date_stripped'))
            if not ed and not date_stripped:
                continue
            if ed and ed[:10] < today_str:
                continue
            start_time = '' if date_stripped else ed
            mt = (event.get('memory_type') or 'durable').strip().lower()
            if mt not in ('durable', 'milestone', 'transactional'):
                mt = 'durable'
            db.add_pending_event(
                event_id=uuid.uuid4().hex,
                title=(event.get('title') or 'Event').strip(),
                start_time=start_time, end_time=event.get('end_date'),
                description=event.get('description') or '',
                all_day=event.get('all_day', True),
                child_name=event.get('child'),
                source_email_id=event.get('gmail_id') or source_id,
                source_subject=(event.get('source_subject_full')
                                or event.get('source_subject') or ''),
                source_sender=event.get('source_sender') or '',
                user_id=owner_uid,
                memory_type=mt,
                activity_type=_normalize_activity_type(event.get('activity_type')),
                priority=bool(event.get('priority')),
                thread_id=event.get('thread_id') or '',
                event_group_id=event.get('event_group_id'),
                # UNDATED_EVENT_PERSIST (2026-08-03). This path already stored
                # the row; what it never got was the RESURFACING half — an
                # undated row is invisible to get_week_ahead_events, so a
                # forwarded/texted item with an untrusted date also rendered in
                # exactly one digest. Stamping the discriminator here puts the
                # forward path on the same 21-day "Date to confirm" carry as
                # the digest path. Gated so OFF changes nothing at all.
                date_stripped=(date_stripped
                               and _undated_event_persist_enabled()))
            events_persisted += 1
        except Exception as pe:
            if log:
                log(f"persist event failed src={source_id}: {type(pe).__name__}: {pe}")

    # Schedule changes (founder pilot 2026-07-19: a texted "half day of camp
    # Tuesday" parsed as a schedule_change and then VANISHED — this loop only
    # persisted events + actions). Mirror main.py's canonical persist:
    # pending_events row with memory_type='schedule_change', so the digest's
    # red-flag block renders it with full affordances.
    for sc in parsed.get('schedule_changes', []) or []:
        try:
            change_text = (sc.get('change') or '').strip()
            sc_date = (sc.get('date') or '').strip()
            sc_stripped = bool(sc.get('_date_stripped'))
            if not change_text:
                continue
            # Same survive-undated contract as events: a grounding-stripped
            # schedule_change persists undated (start_time='') rather than being
            # dropped by the empty-date skip. Never-dated (and OFF-path) changes
            # skip as before; a real past date still skips.
            if not sc_date and not sc_stripped:
                continue
            if sc_date and sc_date[:10] < today_str:
                continue
            new_time = (sc.get('new_time') or '').strip()
            start_time = '' if sc_stripped else sc_date
            if new_time and start_time and 'T' not in start_time and ' ' not in start_time:
                try:
                    import re as _re_t
                    m = _re_t.match(r'^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$',
                                    new_time, _re_t.IGNORECASE)
                    if m:
                        hh = int(m.group(1)); mm = int(m.group(2) or 0)
                        mer = (m.group(3) or '').lower()
                        if mer == 'pm' and hh < 12: hh += 12
                        elif mer == 'am' and hh == 12: hh = 0
                        start_time = f"{sc_date[:10]} {hh:02d}:{mm:02d}"
                except Exception:
                    pass
            db.add_pending_event(
                event_id=uuid.uuid4().hex,
                title=change_text,
                start_time=start_time,
                description=sc.get('description') or '',
                all_day=not (' ' in start_time),
                child_name=sc.get('child'),
                source_email_id=sc.get('gmail_id') or source_id,
                source_subject=(sc.get('source_subject') or ''),
                source_sender=sc.get('source_sender') or '',
                user_id=owner_uid,
                memory_type='schedule_change',
                activity_type=_normalize_activity_type(sc.get('activity_type')),
                priority=True,
                thread_id=sc.get('thread_id') or '')
            events_persisted += 1
        except Exception as pe:
            if log:
                log(f"persist schedule_change failed src={source_id}: {type(pe).__name__}: {pe}")

    actions_persisted = 0
    # items_to_bring persist as bring-type action rows (4th bucket; same
    # vanish-class as schedule_changes — founder pilot 2026-07-19). Their
    # text field is 'item', normalized into a task.
    _bring_as_actions = []
    for br in parsed.get('items_to_bring', []) or []:
        txt = (br.get('item') or br.get('task') or '').strip()
        if not txt:
            continue
        b2 = dict(br)
        b2['task'] = txt if txt.lower().startswith(('bring', 'send', 'pack')) \
            else f'Bring: {txt}'
        _bring_as_actions.append(b2)
    for item in list(parsed.get('action_items', [])) + _bring_as_actions:
        try:
            task = (item.get('task') or '').strip()
            if not task:
                continue
            db.add_action_item(
                item_id=uuid.uuid4().hex, task=task, user_id=owner_uid,
                deadline=item.get('deadline'), urgency=item.get('urgency', 'low'),
                child_name=item.get('child'),
                source_email_id=item.get('gmail_id') or source_id,
                source_subject=item.get('source_subject_full') or '',
                item_type='action',
                activity_type=_normalize_activity_type(item.get('activity_type')),
                priority=bool(item.get('priority')),
                thread_id=item.get('thread_id') or '',
                event_group_id=item.get('event_group_id'),
                parent_actionable=item.get('parent_actionable'))
            actions_persisted += 1
        except Exception as pa:
            if log:
                log(f"persist action failed src={source_id}: {type(pa).__name__}: {pa}")

    return events_persisted, actions_persisted


def _submitted_email_standalone_extractor_enabled() -> bool:
    """SUBMITTED_EMAIL_STANDALONE_EXTRACTOR, default OFF, read at call time
    (house idiom — same pattern as every other simple bool flag reader, e.g.
    grade_utils._namelist_full_enabled). ON: `_default_parser` returns
    `submitted_email_extractor.SubmittedEmailExtractor` instead of the full
    `ClaudeParser` for the SMS/save@ user_submitted path — same extraction
    prompt, same post-extraction passes, without constructing the
    12,000+ line inbox-scanning class just to parse one synthetic email.
    OFF = byte-identical (`_default_parser` still returns a `ClaudeParser`).
    SUNSET: retire once ON two clean weeks with no output difference on the
    SMS extraction bench, then delete this flag and the ClaudeParser
    branch in `_default_parser`."""
    return (os.environ.get('SUBMITTED_EMAIL_STANDALONE_EXTRACTOR', '')
            .strip().lower() in ('1', 'true', 'yes', 'on'))


def _default_parser(db, user, user_tz):
    """Build the user_submitted extractor for this user the same way
    reparse does. Only reached on the real path — tests inject
    parser_factory.

    user_submitted=True (the ClaudeParser branch) / this being the
    submitted-email path at all (the standalone branch): everything
    reaching this factory was DELIBERATELY sent in by the parent (forwarded
    to save@, or texted to the SMS number), never scraped from her inbox.
    That drops the skip-casual-conversation and school-official vetoes,
    which are right for inbox scanning and wrong here (founder pilot
    2026-07-25: a texted screenshot of friends settling on dinner Tuesday
    came back "I couldn't find a date or to-do")."""
    from main import load_config

    config = load_config()
    user_id = user['id']
    user_name = (user.get('display_name', '').split()[0]
                 if user.get('display_name') else None)
    prefs = db.get_user_priorities(user_id)
    known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
    model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')

    if _submitted_email_standalone_extractor_enabled():
        from submitted_email_extractor import SubmittedEmailExtractor
        return SubmittedEmailExtractor(
            model=model,
            user_name=user_name, priorities=prefs.get('priorities'),
            watch_keywords=prefs.get('watch_keywords'),
            skip_topics=prefs.get('skip_topics'),
            known_children=known_children, user_id=user_id, db=db,
            timezone=user_tz, user_submitted=True)

    from claude_parser import ClaudeParser
    return ClaudeParser(
        model=model,
        user_name=user_name, priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=known_children, user_id=user_id, db=db,
        timezone=user_tz, user_submitted=True)


def _summarize_extracted(events: int, actions: int) -> dict:
    """Compact detail the confirmation email uses to name what landed."""
    return {'events': events, 'actions': actions}
