#!/usr/bin/env python3
"""
DailyNest digest pipeline.

Public entry points:
    run_digest_for_user(user_id, recipient_emails=None, job_id=None)
        Multi-user production path. Called by the scheduler and by
        /admin endpoints in web_server.py.

This module is library-only. There is no __main__ entry point — the
service is started by gunicorn (see render.yaml) and the digest jobs
are scheduled via APScheduler inside web_server.py.
"""

import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
import pytz
from time_utils import today_iso, user_local_as_of_enabled

from database import Database
from gmail_client import GmailClient
from claude_parser import ClaudeParser
from calendar_client import CalendarClient
from digest_sender import DigestSender
from smart_scanner import SmartScanner


def _user_local_as_of(tz_name, now=None):
    """The `as_of` day to hand the durable read-filters
    (db.get_week_ahead_events / db.get_open_action_items), or None.

    Those queries anchor on SQLite's `date('now')`, which on Render is the UTC
    day. UTC is never BEHIND a US timezone, so from the UTC rollover in the
    parent's zone (20:00 ET in August; 19:00 ET from 2026-11-01, which is when
    the whole 7 PM ET cohort crosses the line) until her local midnight, every
    event and to-do dated TODAY is filtered out in SQL — before the renderer's
    correct per-user bucketing can see it, and with no Hidden-footer entry,
    because the row is never selected. One-directional: it can only drop.

    Returns None (= keep today's server-clock behavior, byte-identical) when
    USER_LOCAL_AS_OF is off or the local day can't be computed. Uses the
    existing tz mechanism (time_utils.today_iso, the same helper the pipeline
    already anchors its parent-local "today" on) rather than adding a second
    way to compute a user-local date.

    `now` is an optional injected instant (test-only; no call site passes it),
    which is what makes the evening boundary observable without waiting for
    20:00 ET.
    """
    try:
        if not user_local_as_of_enabled():
            return None
        return today_iso(tz_name, now) or None
    except Exception as e:  # fail-open: never raise into the pipeline
        print(f"[Digest] user-local as_of unavailable, using server day: {e}")
        return None


def _memory_normal_path_gate(user_email):
    """Evaluate the opt-in memory route, failing closed when requested."""
    enabled_requested = str(os.environ.get(
        'BRIEFING_MEMORY_NORMAL_PATH_ENABLED') or '').strip().lower() in {
            '1', 'true', 'yes', 'on'}
    try:
        import oneshot_digest
        from briefing_memory_live import normal_path_enabled_for
        return bool(oneshot_digest.one_brain_two_layer_enabled_for(user_email)
                    and normal_path_enabled_for(user_email))
    except Exception as exc:
        if enabled_requested:
            raise RuntimeError(
                f'memory normal path gate failed: {exc}') from exc
        print(f'[memory-normal] gate check skipped: {exc}')
        return False


# A3 — pre-send distribution sanity check thresholds.
# Trigger only on enough volume to make distribution meaningful
# (random fluctuation at low counts shouldn't cross into Family).
SANITY_MIN_ITEMS = 5
SANITY_DOMINANCE_FLOOR = 0.95  # >= 95% to one kid in a 2+ kid household

# School-wide title patterns that the rule-based fallback flips to
# Family when the distribution looks lopsided. Mirrors the
# SHARED-SCHOOL OVERRIDE prompt rule (claude_parser.py) — defense in
# depth in case the prompt rule didn't fire.
# Unambiguous school-wide substrings A3 flips regardless of position.
# NOTE (V10, 2026-05-29 audit): 'family friday'/'family night' were REMOVED.
# Those are position-ambiguous — "Lyla -- Family Friday: 1C ..." is a
# kid-specific series that must stay on the kid. The leading-only case
# ("Family Friday Potluck") is now handled by attribution_rules.
# is_all_school_title's ^family anchor (added to the flip condition below),
# which matches attribution_rules step 6c exactly so the two layers can't
# contradict each other.
SANITY_SCHOOL_WIDE_PHRASES = (
    'all school ', 'school closed', 'all grades', 'early dismissal',
    'closing assembly', 'memorial day', 'spring break',
    'summer break', 'winter break',
    'parent committee', 'pta meeting', 'head of school',
    'board meeting', 'town hall', 'parents association',
    'school-wide',
)


def _pre_send_sanity_check(parsed_data: dict, db, user_id: str) -> dict:
    """A3 — distribution sanity check applied right before the digest
    is sent. If a 2+ kid household has >= 95% of items attributed to
    a single kid AND total items >= 5, scan that kid's items for
    school-wide title patterns and flip those to "Family". Defense in
    depth against the Heather Soffer 2026-05-27 bug where the parser's
    keyword-richness tiebreaker beat the SHARED-SCHOOL OVERRIDE rule
    on emails that should have been Family.

    Modifies parsed_data in place AND returns it for chain-friendliness.
    Always fail-open: any exception logs and leaves parsed_data
    unchanged. The check is BLOCKING-FREE — never raises.
    """
    try:
        children = db.get_user_children(user_id) or []
        if len(children) < 2:
            return parsed_data  # single-kid household, no distribution to check
        kid_names_lower = {(c.get('name') or '').strip().lower()
                            for c in children
                            if (c.get('name') or '').strip()}
        if not kid_names_lower:
            return parsed_data

        # Count per-kid attribution across events + action_items
        all_items = (
            list(parsed_data.get('events') or [])
            + list(parsed_data.get('action_items') or [])
            + list(parsed_data.get('items_to_bring') or [])
        )
        kid_counts: dict = {}
        for it in all_items:
            kid = (it.get('child') or '').strip()
            if not kid:
                continue
            kid_lower = kid.lower()
            if kid_lower in kid_names_lower:
                kid_counts[kid] = kid_counts.get(kid, 0) + 1

        total = sum(kid_counts.values())
        if total < SANITY_MIN_ITEMS:
            return parsed_data
        if not kid_counts:
            return parsed_data
        dominant_kid = max(kid_counts, key=kid_counts.get)
        dominance = kid_counts[dominant_kid] / total
        if dominance < SANITY_DOMINANCE_FLOOR:
            return parsed_data

        # Distribution is lopsided. Scan the dominant kid's items for
        # school-wide title patterns and flip those to Family.
        flipped = []
        for bucket_name in ('events', 'action_items', 'items_to_bring'):
            for it in (parsed_data.get(bucket_name) or []):
                if (it.get('child') or '').strip() != dominant_kid:
                    continue
                # action_items use 'task', items_to_bring use 'item',
                # events use 'title' — check whichever exists
                text = (
                    it.get('title') or it.get('task') or it.get('item') or ''
                ).strip().lower()
                if not text:
                    continue
                # V10: flip on an unambiguous substring OR on the shared
                # is_all_school_title detector (used by parser step 6c). Using
                # the same detector converges the two layers: its ^family
                # anchor keeps "Lyla -- Family Friday" on the kid while still
                # catching a leading "Family Friday", and it adds coverage
                # (field day, pride march, open house, etc.) A3 lacked.
                try:
                    from attribution_rules import is_all_school_title
                    _all_school = is_all_school_title(text)
                except Exception:
                    _all_school = False
                if any(phrase in text for phrase in SANITY_SCHOOL_WIDE_PHRASES) or _all_school:
                    # Converge with the parser's single-kid-school rule: if the
                    # dominant kid is the SOLE enrollee at their school, an
                    # all-school notice from that school is legitimately theirs
                    # — don't re-flip it to Family (that would undo the
                    # attribution fix). Stays Family when siblings share the
                    # school. Fail-open: any error -> flip as before.
                    try:
                        from attribution_rules import _is_only_kid_at_their_school
                        if _is_only_kid_at_their_school(dominant_kid, children):
                            continue
                    except Exception:
                        pass
                    it['child'] = 'Family'
                    flipped.append({
                        'bucket': bucket_name,
                        'title': text[:80],
                        'was': dominant_kid,
                    })

        if flipped:
            print(
                f"[Digest sanity-check] uid={user_id} 2+ kid household, "
                f"{kid_counts[dominant_kid]}/{total} items ({dominance:.0%}) "
                f"attributed to {dominant_kid!r}. Flipped {len(flipped)} "
                f"school-wide items to Family: {flipped}"
            )
    except Exception as e:
        print(f"[Digest sanity-check] failed (non-fatal): {e}")
    return parsed_data


# LUP activity_type taxonomy — the closed set the parser emits per item.
# Anything off-list gets coerced to 'other' before persisting so the
# learned_patterns aggregator sees a stable vocabulary. See
# memory/lup_rate_based_promotion.md.
_VALID_ACTIVITY_TYPES = frozenset({
    'school', 'sports', 'arts', 'academic', 'fundraising', 'medical',
    'commerce', 'kid_party', 'other_social', 'admin', 'camp',
    'religious', 'other',
})


def _normalize_activity_type(raw):
    """Coerce parser's activity_type to a valid bucket.
    Off-list → 'other'. Empty/None → None (no signal)."""
    if not raw:
        return None
    s = str(raw).strip().lower()
    return s if s in _VALID_ACTIVITY_TYPES else 'other'


def _door_kid_source_of(item):
    """Persist the clue door's decision. None if the door did not run."""
    if not isinstance(item, dict):
        return None
    src = (item.get('door_kid_source') or '').strip()
    return src or None


def persist_parsed_like_initial_scan(db, user_id, parsed_data, user_tz,
                                     log_prefix='[InitialScan]', source_emails=None):
    """Write parser output the way the signup/admin initial scan does.

    No digest, no customer email. One persistence rule for initial scan
    and the 2026-08-26 exact-ID outage replay. Counts `events_persisted`
    the same way the initial scan always has (every successful add_*
    call, including a dedup hit). Also reports added vs deduped so
    recovery never calls a folded twin a new row.
    """
    parsed_data = parsed_data or {}
    counts = {
        'events_persisted': 0,
        'action_items_persisted': 0,
        'events_added': 0,
        'events_deduped': 0,
        'actions_added': 0,
        'actions_deduped': 0,
        'persist_errors': [],
    }
    today_str = today_iso(user_tz)
    for event in parsed_data.get('events', []):
        try:
            event_date = (event.get('date') or '').strip()
            if not event_date:
                continue
            if event_date[:10] < today_str:
                continue
            title = (event.get('title') or '').strip() or 'Event'
            memory_type = (event.get('memory_type') or 'durable').strip().lower()
            if memory_type not in ('durable', 'milestone', 'transactional'):
                memory_type = 'durable'
            new_id = str(uuid.uuid4())
            returned = db.add_pending_event(
                event_id=new_id,
                title=title,
                start_time=event_date,
                end_time=event.get('end_date'),
                description=event.get('description') or '',
                all_day=event.get('all_day', True),
                child_name=event.get('child'),
                source_email_id=event.get('gmail_id') or '',
                source_mailbox_user_id=_source_mailbox_for_row(event, source_emails),
                source_subject=event.get('source_subject_full') or event.get('source_subject') or '',
                source_sender=event.get('source_sender') or '',
                user_id=user_id,
                memory_type=memory_type,
                activity_type=_normalize_activity_type(event.get('activity_type')),
                priority=bool(event.get('priority')),
                thread_id=event.get('thread_id') or '',
                event_group_id=event.get('event_group_id'),
                door_kid_source=_door_kid_source_of(event),
            )
            counts['events_persisted'] += 1
            event['event_id'] = returned
            if returned == new_id:
                counts['events_added'] += 1
            else:
                counts['events_deduped'] += 1
        except Exception as e:
            import traceback as _tb
            _title = (event.get('title') or '').strip() or 'Event'
            _date = (event.get('date') or '').strip()
            msg = (
                f"{log_prefix} persist-fail event uid={user_id} "
                f"title={_title!r} kid={event.get('child')!r} "
                f"date={_date!r} src_email={event.get('gmail_id')!r} "
                f"exc_type={type(e).__name__} exc={e!r}"
            )
            print(msg)
            _tb.print_exc()
            counts['persist_errors'].append(msg)
            continue

    for item in parsed_data.get('action_items', []):
        try:
            task = (item.get('task') or '').strip()
            if not task:
                continue
            new_id = str(uuid.uuid4())
            returned = db.add_action_item(
                item_id=new_id,
                task=task,
                user_id=user_id,
                deadline=item.get('deadline'),
                urgency=item.get('urgency', 'low'),
                child_name=item.get('child'),
                source_email_id=item.get('gmail_id') or '',
                source_mailbox_user_id=_source_mailbox_for_row(item, source_emails),
                source_subject=item.get('source_subject_full') or '',
                item_type='action',
                activity_type=_normalize_activity_type(item.get('activity_type')),
                priority=bool(item.get('priority')),
                thread_id=item.get('thread_id') or '',
                event_group_id=item.get('event_group_id'),
                parent_actionable=item.get('parent_actionable'),
                door_kid_source=_door_kid_source_of(item),
            )
            counts['action_items_persisted'] += 1
            item['_action_id'] = returned
            if returned == new_id:
                counts['actions_added'] += 1
            else:
                counts['actions_deduped'] += 1
        except Exception as e:
            import traceback as _tb
            _task = (item.get('task') or '').strip() or '(empty)'
            msg = (
                f"{log_prefix} persist-fail action uid={user_id} "
                f"task={_task!r} kid={item.get('child')!r} "
                f"deadline={item.get('deadline')!r} "
                f"src_email={item.get('gmail_id')!r} "
                f"exc_type={type(e).__name__} exc={e!r}"
            )
            print(msg)
            _tb.print_exc()
            counts['persist_errors'].append(msg)
            continue

    try:
        db.save_history_items(user_id, parsed_data)
    except Exception as e:
        print(f"{log_prefix} history items save failed: {e}")
        counts['persist_errors'].append(f'history: {e}')

    try:
        for ent in parsed_data.get('entities', []) or []:
            etype = (ent.get('type') or '').strip().lower()
            name = (ent.get('name') or '').strip()
            kid = (ent.get('child') or 'Family').strip()
            if not etype or not name:
                continue
            db.upsert_extracted_entity(
                user_id=user_id,
                child_name=kid,
                entity_type=etype,
                name=name,
                role_hint=(ent.get('role_hint') or None),
                source_email_id=(ent.get('gmail_id') or None),
            )
        for sig in parsed_data.get('kid_profile_signals', []) or []:
            kid = (sig.get('child') or '').strip()
            if not kid or kid.lower() in ('family', 'unknown', 'both', ''):
                continue
            activities = sig.get('activities') or []
            db.update_kid_profile(
                user_id=user_id,
                child_name=kid,
                school=sig.get('school'),
                teacher=sig.get('teacher'),
                grade=sig.get('grade'),
                classroom=sig.get('classroom'),
                activities=activities if activities else None,
                source_email_id=(sig.get('gmail_id') or None),
                resolution_source=(sig.get('kid_resolution_source') or None),
                resolution_detail=(sig.get('kid_resolution_detail') or None),
            )
    except Exception as e:
        print(f"{log_prefix} entity/profile save failed: {e}")
        counts['persist_errors'].append(f'entity/profile: {e}')

    try:
        for cl in parsed_data.get('class_life', []) or []:
            kid = (cl.get('child') or '').strip()
            narrative = (cl.get('narrative') or '').strip()
            if not kid or not narrative:
                continue
            db.upsert_class_life_entry(
                user_id=user_id,
                child_name=kid,
                narrative=narrative,
                headline_phrase=cl.get('headline_phrase') or None,
                source_email_id=cl.get('gmail_id') or None,
                source_subject=cl.get('source_subject') or None,
            )
    except Exception as e:
        print(f"{log_prefix} class_life save failed: {e}")
        counts['persist_errors'].append(f'class_life: {e}')

    if source_emails is not None:
        _retain_selected_native_sources(db, user_id, parsed_data, source_emails)
    return counts


def _surfacing_gate_pass(distinct_email_count: int,
                           distinct_sender_count: int) -> bool:
    """Gate that decides whether a discovered_kids row is strong enough
    to surface in the digest's "Is this your child?" block.

    Pure function — pass distinct counts in, get a boolean out.

    Rule: surface if the name appears across at least 2 distinct sender
    domains, OR has been mentioned across at least 3 distinct emails.

    Why this rule (May 2026): tonight's Empire Baseball memorial
    newsletter mentioned "Ethan Falkowitz" 12+ times in a single email
    from a single sender, and the previous logic (mention_count >= 1)
    surfaced "Ethan" as a suggestion. Real third-party data, not the
    user's kid. The OR-gate suppresses that case cleanly while still
    surfacing real kids with multi-source or multi-email evidence.

    Edge case: distinct_sender_count == 0 (older pending_events rows
    pre-date the source_sender column migration). The OR clause still
    allows multi-email evidence to pass without sender data.
    """
    if distinct_email_count >= 3:
        return True
    if distinct_sender_count >= 2:
        return True
    return False


def _build_known_kid_aliases(known_children, parent_first_name=None):
    """Flat alias set used by all three discovery paths to skip names that
    already correspond to a registered child.

    Per child, the aliases are: full lowercased name, the first whitespace
    token (catches the "Vivienne Davis" -> "Vivienne" pattern when the
    parser pulls a multi-word name from email subjects but the child is
    registered with just a first name), and any keywords declared on the
    children row (JSON list post-migration, comma-separated string for
    legacy rows). Mirrors the same-school demoter at
    claude_parser.py:2326-2338. Parent's first name is added so "Hi Alix"
    mentions in inbox emails don't surface as a child suggestion.

    Does NOT handle nicknames whose first token differs from any child
    name token (e.g. "Benji" against a child registered only as
    "Benjamin Gold"). Those need either a keyword declaration on the
    child row or a future canonical-identity layer.

    Parallel implementation: database.py:Database._resolve_to_existing_child.
    Same children + keywords source, same 3-tier match logic, different
    output shape (this returns an alias set for filter-time gate; the
    resolver returns a row dict for write-time canonicalization).
    The parent_first_name expansion here is the ONE documented divergence
    — the resolver doesn't know about parents because parent-name
    awareness lives in claude_parser.py:_enforce_user_name_guard at the
    routing layer. Equivalence enforced by
    tests/test_resolver_discovery_parity.py — if you change either
    side, that test is your tripwire.
    """
    aliases = set()
    for child in known_children or []:
        name = (child.get('name') or '').strip().lower()
        if not name:
            continue
        aliases.add(name)
        tokens = name.split()
        if tokens and tokens[0] != name:
            aliases.add(tokens[0])
        # Fold keywords + nicknames into the alias set. Same iteration
        # shape across both columns. Nicknames is a post-Phase-B column
        # capturing identity aliases (Benji for Benjamin); keywords is
        # the older column capturing institutional context (teacher
        # names, room codes). Both contribute aliases that should
        # suppress promotion to discovered_kids.
        for column in ('keywords', 'nicknames'):
            kws = child.get(column) or ''
            if isinstance(kws, list):
                for k in kws:
                    if isinstance(k, str) and k.strip():
                        aliases.add(k.strip().lower())
            elif isinstance(kws, str) and kws:
                for k in kws.split(','):
                    alias = k.strip().lower()
                    if alias:
                        aliases.add(alias)
    if parent_first_name:
        pn = parent_first_name.strip().lower()
        if pn:
            aliases.add(pn)
    return aliases


def _is_known_kid_name(raw_name, aliases):
    """True if the parser-extracted name matches a known kid alias by
    full-string OR first-token. The first-token side catches the case
    where the parser pulls a multi-word form like "Vivienne Davis" from
    an email subject but the child is registered as "Vivienne". Both
    sides are needed because aliases also contains stand-alone keywords
    (which might themselves be multi-word, e.g. "Big J")."""
    raw_lower = (raw_name or '').strip().lower()
    if not raw_lower:
        return False
    if raw_lower in aliases:
        return True
    tokens = raw_lower.split()
    if tokens and tokens[0] in aliases:
        return True
    return False


def load_config():
    """Load configuration from config.yaml."""
    config_path = Path(__file__).parent / "config.yaml"
    if not config_path.exists():
        print(f"Error: config.yaml not found at {config_path}")
        print("Please copy config.yaml.example to config.yaml and edit it.")
        sys.exit(1)

    with open(config_path) as f:
        return yaml.safe_load(f)


def _build_gmail_client_from_creds(creds):
    """Construct a GmailClient bound to in-memory OAuth credentials.

    Bypasses GmailClient.__init__, which tries file-based auth. Used by
    both the per-user and per-household scan paths so the household path
    can build one client per member without re-implementing the OAuth
    plumbing.
    """
    from googleapiclient.discovery import build
    from gmail_client import GmailClient
    import google_auth_httplib2, httplib2

    gmail_client = GmailClient.__new__(GmailClient)
    gmail_client.credentials_dir = None
    gmail_client.creds = creds
    http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
    gmail_client.service = build('gmail', 'v1', http=http)
    return gmail_client


def _bind_mailbox(gmail_client, user_id):
    """Tell a scan client whose mailbox it reads (users.id).

    That id is the whole scope of cross-day attachment-transcript reuse
    (attachment_transcripts.py): no id, no reuse. Tolerates the bare stand-in
    objects tests hand in for the client."""
    try:
        gmail_client._mailbox_user_id = str(user_id) if user_id else None
    except Exception:
        pass
    return gmail_client


def _stamp_scanned_mailbox(emails, mailbox_user_id):
    """The scanner's authenticated account owns these sources, not the model."""
    result = []
    for original in emails or []:
        if not isinstance(original, dict):
            continue
        row = dict(original)
        row['source_mailbox_user_id'] = mailbox_user_id
        row['gmail_id'] = str(row.get('gmail_id') or row.get('id')
                              or row.get('message_id') or '').strip()
        result.append(row)
    return result


def _dedup_household_sources(emails):
    """Keep mailbox-local identities; collapse only identical full content."""
    import json
    seen_ids, seen_content, result = set(), set(), []
    for row in emails:
        source_id = str(row.get('gmail_id') or row.get('id') or row.get('message_id') or '')
        identity = (row.get('source_mailbox_user_id'), source_id)
        body = str(row.get('_source_archive_body') if '_source_archive_body' in row
                   else row.get('body') or '')
        content = json.dumps([row.get('subject'), row.get('sender'),
                              row.get('date') or row.get('sent_date'), body,
                              row.get('raw_html') or '', row.get('source_parts') or []],
                             sort_keys=True, default=str)
        if source_id and identity in seen_ids:
            continue
        if body.strip() and content in seen_content:
            continue
        if source_id:
            seen_ids.add(identity)
        if body.strip():
            seen_content.add(content)
        result.append(row)
    return result


def _source_mailbox_for_row(item, emails):
    """An ambiguous source ID cannot establish a household mailbox."""
    source_id = str(item.get('source_email_id') or item.get('gmail_id') or '').strip()
    mailboxes = {str(row.get('source_mailbox_user_id') or '')
                 for row in emails or [] if isinstance(row, dict)
                 and str(row.get('gmail_id') or row.get('id') or row.get('message_id') or '').strip() == source_id}
    return next(iter(mailboxes)) if source_id and len(mailboxes) == 1 and '' not in mailboxes else None


def _retain_selected_native_sources(db, user_id, parsed, emails):
    """Archive fetched originals only after exact source-backed item saves."""
    import native_sources
    from source_email_links import native_gmail_id
    if not native_sources.enabled():
        return
    by_source = {}
    for email in emails or []:
        if not isinstance(email, dict):
            continue
        gid = str(email.get('gmail_id') or email.get('id') or email.get('message_id') or '')
        by_source.setdefault(gid, []).append(email)
    saved = set()
    for key, kind, id_key in (
            ('events','event','event_id'), ('_hidden_events','event','event_id'),
            ('schedule_changes','event','event_id'), ('action_items','action','_action_id'),
            ('items_to_bring','action','_action_id'), ('_hidden_actions','action','_action_id'),
            ('_hidden_brings','action','_action_id')):
        for item in parsed.get(key) or []:
            item_id = item.get(id_key)
            if not item_id:
                continue
            row = (db.get_pending_event(item_id) if kind=='event' else db.get_action_item(item_id))
            if not row or row.get('user_id') != user_id:
                raise ValueError('Native source item ownership could not be verified')
            gid = str(row.get('source_email_id') or '')
            if not native_gmail_id(gid) or gid not in by_source:
                continue  # Stored memory has no new intake snapshot this run.
            mailbox = _source_mailbox_for_row({'gmail_id':gid}, emails)
            if not mailbox:
                raise ValueError('Native source mailbox is ambiguous')
            if row.get('source_mailbox_user_id') != mailbox:
                raise ValueError('Saved item source mailbox could not be verified')
            if (mailbox,gid) in saved:
                continue
            source=next(e for e in by_source[gid] if e.get('source_mailbox_user_id')==mailbox)
            result=db.save_native_source(user_id,gid,mailbox,
                str(source.get('subject') or ''),str(source.get('sender') or ''),
                str(source.get('_source_archive_body') if '_source_archive_body' in source
                    else source.get('body') or ''),str(source.get('raw_html') or ''),
                bool(source.get('truncated') or source.get('body_truncated')))
            if result != gid:
                raise ValueError('Native source archive was not confirmed')
            saved.add((mailbox,gid))


def _household_oneshot_source_loader(db, user, days=2,
                                     health_failures=None):
    """Gather every household inbox directly for Digest 2.0.

    This deliberately bypasses SmartScanner. 2.0 owns relevance decisions, so
    sending a scanner-filtered corpus into it would leave paired households on
    part of the 1.0 pipeline even after the fleet cutover.
    """
    from inbox_health import inbox_health_disclosure_enabled, first_name_for

    health_failures = health_failures if health_failures is not None else []

    def note_failure(member):
        if not inbox_health_disclosure_enabled():
            return
        try:
            token = db.get_user_tokens(member['id']) or {}
            last_ok = token.get('updated_at')
        except Exception:
            last_ok = None
        health_failures.append({
            'first_name': first_name_for(
                member.get('display_name'), member.get('email')),
            'email': member.get('email'),
            'last_success_at': last_ok,
        })

    def load(mode, as_of):
        if mode not in ('current', 'may1'):
            raise ValueError('Unknown household source window')
        import oneshot_digest
        household_id = user.get('household_id')
        members = db.fetch_active_users_for_household(household_id) if household_id else []
        if not members:
            raise ValueError('No active household source accounts')
        gathered = []
        succeeded = 0
        for member in members:
            try:
                rows = (oneshot_digest.gather_may1_emails(
                    member['id'], as_of=as_of)
                    if mode == 'may1' else
                    oneshot_digest._fetch_window_emails(
                        member['id'], days=days))
                gathered.extend(_stamp_scanned_mailbox(rows, member['id']))
                succeeded += 1
            except Exception as exc:
                print(f"[oneshot] household {household_id} source failed for "
                      f"{member.get('email')}: {type(exc).__name__}: {exc}")
                note_failure(member)
        if not succeeded:
            raise ValueError('No household inbox could be read')
        return _dedup_household_sources(gathered)
    return load


def _merge_durable_open_actions(parsed_actions, durable_rows):
    """Merge durable OPEN to-dos (from db.get_open_action_items — not done, not
    dismissed, not past) into this run's parsed action_items, deduped by
    normalized task text. So an open RSVP/form scanned days ago keeps showing
    until handled, instead of vanishing after the single day it was scanned
    (Findings #3/#16). Mirrors how coming_up events are durably re-loaded.
    DB rows are mapped to the render shape ('child' is the field the renderer
    reads; the column is child_name)."""
    out = list(parsed_actions or [])
    seen = {' '.join((a.get('task') or '').lower().split())
            for a in out if (a.get('task') or '').strip()}
    for r in (durable_rows or []):
        key = ' '.join((r.get('task') or '').lower().split())
        if not key or key in seen:
            continue
        seen.add(key)
        kid = r.get('child_name') or r.get('child') or ''
        out.append({
            'task': r.get('task'),
            'deadline': r.get('deadline') or None,
            'child': kid,
            'child_name': kid,
            'urgency': r.get('urgency') or 'medium',
            'source_email_id': r.get('source_email_id') or '',
            'source_subject': r.get('source_subject') or '',
            'item_id': r.get('item_id'),
            'related_event_title': r.get('related_event_title'),
            # Fields the renderer keys on — without them a resurfaced row is
            # invisible to the surfaces built for it (2026-07-12: the
            # 'On your list' section never rendered in ANY real send because
            # this mapping dropped parent_actionable, so the pa==1 filter
            # discarded every durable row; unit tests passed on hand-built
            # dicts that carried the tag).
            'parent_actionable': r.get('parent_actionable'),
            '_action_id': r.get('item_id'),
            'gmail_id': r.get('source_email_id') or '',
            'activity_type': r.get('activity_type'),
            'priority': r.get('priority'),
            '_durable_open': True,
        })
    return out


def _persist_and_filter_action_items(db, parsed_data, user_id, base_url, source_emails=None):
    """Persist parsed action_items + items_to_bring to the action_items
    table, drop the ones the parent already marked done/dismissed, and stamp
    a _done_url on the survivors.

    Extracted from run_digest_for_user (audit V3, 2026-05-29) so the
    per-item failure isolation is unit-testable. Mutates parsed_data in
    place.

    Per-item try/except (V3 fix): a single add_action_item failure (e.g.
    sqlite3.OperationalError 'database is locked' under in-process scheduler
    write contention) must skip ONLY that item — not abort the loop and ship
    the raw, unfiltered parser list (which would resurface done/dismissed
    items and strip every 'mark done' link). Mirrors the events-persist loop.
    """
    filtered_actions = []
    for item in parsed_data.get('action_items', []):
        try:
            task = (item.get('task') or '').strip()
            if not task:
                continue
            action_id = db.add_action_item(
                item_id=str(uuid.uuid4()),
                task=task,
                user_id=user_id,
                deadline=item.get('deadline'),
                urgency=item.get('urgency', 'low'),
                child_name=item.get('child'),
                source_email_id=item.get('gmail_id') or '',
                source_mailbox_user_id=_source_mailbox_for_row(item, source_emails),
                source_subject=item.get('source_subject_full') or '',
                item_type='action',
                activity_type=_normalize_activity_type(item.get('activity_type')),
                priority=bool(item.get('priority')),
                thread_id=item.get('thread_id') or '',
                event_group_id=item.get('event_group_id'),
                parent_actionable=item.get('parent_actionable'),
                attribution_evidence=item.get('_attribution_evidence'),
                door_kid_source=_door_kid_source_of(item),
            )
            if db.is_action_done(action_id):
                continue
            if db.is_action_dismissed(action_id):
                continue  # User said "I don't care" — skip in digest
            item['_action_id'] = action_id
            item['_done_url'] = f"{base_url}/done/{action_id}"
            filtered_actions.append(item)
        except Exception as inner:
            _task = (item.get('task') if isinstance(item, dict) else '') or ''
            print(f"[Digest persist-fail action] uid={user_id} task={_task!r} "
                  f"exc_type={type(inner).__name__} exc={inner!r}")
            continue
    parsed_data['action_items'] = filtered_actions

    filtered_bring = []
    for item in parsed_data.get('items_to_bring', []):
        try:
            text = (item.get('item') or '').strip()
            if not text:
                continue
            action_id = db.add_action_item(
                item_id=str(uuid.uuid4()),
                task=text,
                user_id=user_id,
                deadline=item.get('date_needed'),
                urgency='low',
                child_name=item.get('child'),
                source_email_id=item.get('gmail_id') or '',
                source_mailbox_user_id=_source_mailbox_for_row(item, source_emails),
                source_subject=item.get('source_subject_full') or '',
                item_type='bring',
                activity_type='admin',
                priority=bool(item.get('priority')),
                thread_id=item.get('thread_id') or '',
                event_group_id=item.get('event_group_id'),
                attribution_evidence=item.get('_attribution_evidence'),
                door_kid_source=_door_kid_source_of(item),
            )
            if not db.is_action_done(action_id):
                item['_action_id'] = action_id
                item['_done_url'] = f"{base_url}/done/{action_id}"
                filtered_bring.append(item)
        except Exception as inner:
            _txt = (item.get('item') if isinstance(item, dict) else '') or ''
            print(f"[Digest persist-fail bring] uid={user_id} item={_txt!r} "
                  f"exc_type={type(inner).__name__} exc={inner!r}")
            continue
    parsed_data['items_to_bring'] = filtered_bring


def _finalize_freeze_park(db, job_id, sender):
    """True when this run PARKED a frozen letter instead of sending one.

    The job is then closed as 'skipped', not 'success' (2026-08-30). A
    parked build has delivered nothing, and a success row makes
    digest_recovery.has_letter_today read the family as already served —
    which silently blocked a rebuild after a hold was discarded, and would
    have told the recovery sweep a family had a letter on a morning its
    release failed and they had none. 'skipped' is the same non-sending
    status the first-send readiness gate uses, and scheduler's
    _latest_sending_digest_job already excludes it. Never raises."""
    try:
        if not getattr(sender, '_freeze_parked', False):
            return False
        automatic = bool((getattr(sender, '_freeze_park', None) or {}).get(
            'automatic_advance_snapshot'))
        reason = ('parked: automatic advance snapshot releases at the slot'
                  if automatic else
                  'parked: frozen for review, releases at the slot')
        db.complete_digest_job(job_id, status='skipped', error=reason)
        label = 'advance snapshot' if automatic else 'frozen letter'
        print(f"[freeze] job {job_id} closed as skipped "
              f"({label} parked, not sent)")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[freeze] park job-status write failed (non-fatal): {e}")
        return True


def _finalize_digest_job(db, job_id, cleanup=False):
    """Record post-delivery bookkeeping. NEVER raises (audit V4, 2026-05-29):
    the digest/email has already been delivered by the time this runs, so a
    failure here (e.g. sqlite3.OperationalError 'database is locked' during
    record cleanup under in-process write contention) must NOT propagate to
    the caller's outer except. If it did, a DELIVERED digest would be marked
    'failed' and the scheduler's catch-up logic would re-dispatch it —
    sending the parent (and every co-recipient) a second copy.
    """
    try:
        db.complete_digest_job(job_id, status='success')
    except Exception as e:
        print(f"[Digest] complete_digest_job failed post-delivery "
              f"(digest already sent, not re-raising): {type(e).__name__}: {e}")
    if cleanup:
        try:
            db.cleanup_old_records(days=30)
        except Exception as e:
            print(f"[Digest] cleanup_old_records failed post-delivery "
                  f"(non-fatal): {type(e).__name__}: {e}")


# Trigger sources whose sends the duplicate guard may skip. A watchdog
# retry inherits its parent's trigger, so a retry of a scheduled job is
# 'scheduled' here. week_ahead / code_test send a different letter and
# stay out. An unknown or empty trigger fails open (we cannot tell what
# this job is). repeat=1 on /admin/send-digest is the human "yes I mean
# a second copy" and bypasses the guard without living on this list.
_DUP_GUARD_TRIGGERS = (
    'scheduled', 'catch_up', 'admin', 'recovery', 'manual', 'direct',
    'freeze_release', 'freeze_build', 'billing_success', 'onboarding',
    'connect_attach', 'onboarding_no_card',
)


def duplicate_send_guard_enabled():
    """DUPLICATE_SEND_GUARD (unset = ON). Right before a send, ask
    digest_recovery.history_has_letter_today: if this family already
    got today's briefing in their own timezone, skip this one.

    Aug 31 2026: eleven families got the same letter more than once.
    Admin/manual used to skip the guard entirely (a loop hitting
    /admin/send-digest mailed Becky four times). The old 6-hour window
    let a late catch-up mail Felicia a second copy of the morning
    letter. The watchdog can auto-resolve a job while its thread is
    still writing — that thread must not still send.

    Send-path proof is digest_history only (Resend was called). A
    success job without that row is a hold, a quiet-start, or a
    parked freeze — the 2h hold rerun and a failed orphan with an
    empty inbox must still mail. Recovery still uses has_letter_today.

    Trade: one late letter over a duplicate, and over silence. A
    genuine second copy the same day requires repeat=1. Set 0 to
    disable. SUNSET: permanent kill switch — the guard is a
    correctness floor on delivery.
    """
    raw = (os.environ.get('DUPLICATE_SEND_GUARD') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def _already_sent_recently(db, user_id, job_id, user_email='',
                          allow_repeat=False):
    """True when this job is about to email a letter the family already
    received today — the caller must then skip the send and mark the
    job 'skipped_duplicate' (unless the watchdog already closed it).

    Proof is digest_recovery.history_has_letter_today (same send-slot
    window as recovery, history row only — a letter for LAST night's
    slot that landed after midnight does not count for tonight's). A success/failed job with
    no history is not a mailed letter. A job the watchdog already
    closed must not have its status overwritten.

    Fail-open on a missing user, a missing job, or an unexpected
    error: a missed skip is a duplicate, a wrong skip is a missing
    letter.
    """
    if not duplicate_send_guard_enabled():
        return False
    if allow_repeat:
        print(f"[dup-send-guard] repeat=1, sending anyway for "
              f"{user_email or user_id} (job {job_id})")
        return False
    try:
        job = db.get_digest_job(job_id) if job_id else None
        trigger = ((job or {}).get('trigger_source') or '').strip()
        if trigger not in _DUP_GUARD_TRIGGERS:
            return False
        # Only a real stored status can stop a running thread. A MagicMock
        # or missing value must fail open — otherwise every mocked job
        # looks "already closed" and the letter never sends.
        status_raw = (job or {}).get('status')
        status = status_raw.strip().lower() if isinstance(status_raw, str) else 'running'
        if not status:
            status = 'running'
        user = db.get_user(user_id) if user_id else None
        if not user:
            return False
        import digest_recovery
        now = datetime.now(timezone.utc)
        # A pre-build (freeze_build) runs HOURS before its slot, so the
        # question is "has the UPCOMING slot been served", never "the
        # slot just past" — otherwise every 7am pre-build at 02:00 ET
        # reads yesterday's 7am letter as today's and skips (Alix and
        # Heather, 2026-09-02 06:04 UTC, the first morning after the
        # slot-window rule shipped). Same `upcoming` the pre-builder's
        # own eligibility check asks with.
        _upcoming = (trigger == 'freeze_build')
        if not digest_recovery.history_has_letter_today(
                db, user, now, upcoming=_upcoming):
            return False
        last = None
        try:
            hist = db.get_user_digest_history(user_id, limit=1) or []
            last = (hist[0] or {}).get('sent_at') if hist else None
        except Exception:
            last = 'today'
        print(f"[dup-send-guard] SKIP {trigger} send for "
              f"{user_email or user_id} — already has today's letter"
              f"{f' (sent {last})' if last else ''} (job {job_id})")
        if job and status not in ('running',):
            print(f"[dup-send-guard] job {job_id} already {status}; "
                  f"not overwriting")
            return True
        try:
            db.complete_digest_job(
                job_id, status='skipped_duplicate',
                error=f'duplicate send guard: last letter sent {last}')
        except Exception:
            pass
        return True
    except Exception as e:                                # noqa: BLE001
        print(f"[dup-send-guard] check skipped (fail-open): {e}")
    return False


def _run_oneshot_live_digest(db, user, user_id, user_email, job_id,
                             recipient_emails, config,
                             allow_repeat=False, job_trigger_source=None,
                             source_loader=None, checkpoint_context=None,
                             inbox_health_failures=None):
    """Digest 2.0 live engine. Skips the parser, promoters, and B4.x.

    Fail-closed: a source or model failure means no send. There is no 1.0
    fallback. ``source_loader`` is used by paired households to gather each
    mailbox directly through the 2.0 source reader.
    """
    import oneshot_digest
    from auth import get_user_credentials

    print(f"[oneshot] LIVE path for {user_email} (job {job_id})")
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(
            f"Could not load OAuth credentials for user {user_id}. "
            f"Please re-authenticate.")
    gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)
    base_url = config.get('web_server', {}).get('base_url', 'https://dailynest.io')

    # LETTER LEDGER LIVE (default off, founder only). This path is allowed to
    # write the letter only from the hours-early freeze job. A scheduled,
    # direct, or recovery job may release a stored snapshot elsewhere, but it
    # may never reconstruct the letter at send time.
    _letter_ledger_live = None
    _use_letter_ledger = False
    _advance_context = None
    _ledger_switch = str(
        os.environ.get('LETTER_LEDGER_LIVE_ENABLED') or '').strip().lower()
    if _ledger_switch in ('1', 'true', 'yes', 'on'):
        import letter_ledger_live as _letter_ledger_live
        try:
            _use_letter_ledger = _letter_ledger_live.enabled_for(
                user_email, user=user, db=db, strict=True)
        except Exception as _eligibility_err:
            error = f'live letter ledger eligibility failed: {_eligibility_err}'
            try:
                db.complete_digest_job(job_id, status='failed', error=error[:500])
            except Exception:
                pass
            import first_letter_freeze as _flf_alert
            _flf_alert.alert_advance_failure(
                f'DailyNest: advance build eligibility failed for {user_email}',
                error)
            return None
    # A release that already delivered this morning owns the send. Check
    # before the send-time ledger refusal so the scheduler records a truthful
    # duplicate skip instead of a false architecture failure.
    if _already_sent_recently(db, user_id, job_id, user_email,
                             allow_repeat=allow_repeat):
        return None
    if _use_letter_ledger:
        try:
            import first_letter_freeze as _flf_context
            _advance_context = _flf_context.require_advance_build_context(
                db, user, job_id)
        except Exception as _context_err:
            error = ('live letter ledger requires a current advance snapshot '
                     f'build: {_context_err}')
            print(f"[letter-ledger-live] refusing send-time or stale rebuild "
                  f"for {user_email} (job {job_id}): {_context_err}")
            try:
                db.complete_digest_job(job_id, status='failed', error=error[:500])
            except Exception:
                pass
            _flf_context.alert_advance_failure(
                f"DailyNest: advance snapshot missing for {user_email}",
                "The scheduled send found no delivered or parked advance "
                "snapshot, so nothing shipped.\n\n" + str(_context_err))
            return None

    # May 1 first letter. ONESHOT_FIRST_LETTER_MAY1 ON: a family's FIRST
    # 2.0 letter gathers mail back to May 1 (120-day floor) and briefs
    # THAT — the lookback is in the letter, not a background job for
    # tomorrow. The exactly-once claim is written AFTER that letter
    # persists, so a failed first brief retries May 1 tomorrow instead
    # of getting stuck on a 2-day window with no spring rows. Later
    # mornings peek the claim and stay 2-day. OFF: 2-day brief +
    # background spawn, byte-identical.
    if _use_letter_ledger:
        parsed = _letter_ledger_live.build_letter(
            db, user_id, user_email,
            day=_advance_context['delivery_day'], base_url=base_url)
    else:
        may1_first = oneshot_digest.first_letter_may1_enabled()
        try:
            if not may1_first:
                oneshot_digest.maybe_spawn_cutover_deep_scan(
                    user_id, user_email)
        except Exception as _deep_err:
            print(f"[oneshot] may1 spawn skipped: {_deep_err}")

        # The engine decides whether this family still has an unspent
        # opening-letter deep review.
        source_kwargs = ({'live_source_loader': source_loader}
                         if source_loader is not None else {})
        memory_normal_path = False
        if not _use_letter_ledger:
            memory_normal_path = _memory_normal_path_gate(user_email)
        if memory_normal_path:
            source_kwargs['memory_normal_path'] = True
        parsed = oneshot_digest.run_oneshot_digest(
            db, user_id, days=2, persist=True, base_url=base_url,
            caller_prefix='oneshot_digest',
            first_double_check=True,
            may1_first=may1_first,
            checkpoint_context=checkpoint_context,
            **source_kwargs)
    if parsed.get('error'):
        err = parsed['error']
        print(f"[oneshot] fail-closed for {user_email}: {err}")
        # A dead Google token is a PAUSE, not a failure to alarm on every
        # retry (same rule the 1.0 path applies): stamp reauth_required_at,
        # mark the job skipped_reauth, alert the founder once, queue the
        # reconnect email. The 2.0 path used to alert hourly instead.
        if _is_reauth_error(err):
            try:
                return _handle_reauth_pause(db, user_id, user, job_id,
                                            RuntimeError(str(err)))
            except Exception as _rp_err:
                print(f"[reauth-pause] 2.0 handler failed (non-fatal): {_rp_err}")
        automatic_recovery = False
        try:
            if job_trigger_source == 'recovery':
                # The recovery pass owns the single, deduplicated alert after
                # every attempt is spent. An individual attempt is noise.
                automatic_recovery = True
            elif job_trigger_source == 'freeze_build':
                import first_letter_freeze as _flf_retry
                automatic_recovery = (
                    _flf_retry._freeze_jobs_today(db, user,
                                                  datetime.now(timezone.utc))
                    < 2)
            else:
                import digest_recovery as _drec_retry
                automatic_recovery = (
                    _drec_retry.recovery_enabled()
                    and user_email.lower() in _drec_retry.recovery_accounts())
        except Exception:
            # Unknown recovery state means alert. Silence is only earned by
            # proof that another automatic attempt owns the failure.
            automatic_recovery = False
        oneshot_digest.maybe_alert_failclosed(
            f"DailyNest: 2.0 digest failed closed for {user_email}",
            f"The 2.0 briefing call failed, so nothing shipped.\n\n{err}",
            automatic_recovery=automatic_recovery,
            household_id=(user or {}).get('household_id') or user_id)
        try:
            db.complete_digest_job(
                job_id, status='failed',
                error=f"oneshot fail-closed: {err}"[:500])
        except Exception:
            pass
        return None

    sender = DigestSender(gmail_client, base_url, db, user_id=user_id)
    sender._oneshot_path = True
    sender._inbox_health_failures = inbox_health_failures or []
    sender._briefing_checkpoint_context = checkpoint_context
    # A freeze_build parks final bytes for the exact-snapshot releaser. Every
    # advance build fails closed if it cannot arm that contract. The live
    # ledger uses the separate automatic advance marker.
    _freeze_marked = False
    try:
        import first_letter_freeze as _flf_mark
        _freeze_marked = _flf_mark.arm_sender_for_job(
            sender, db, user, job_id, automatic=_use_letter_ledger,
            advance_context=_advance_context,
            trigger_source=job_trigger_source)
    except Exception as _flf_err:
        error = str(_flf_err)
        try:
            db.complete_digest_job(job_id, status='failed', error=error[:500])
        except Exception:
            pass
        print(f"[freeze] advance build refused: {_flf_err}")
        raise
    if _use_letter_ledger and not (
            _freeze_marked and getattr(sender, '_freeze_park', None)):
        error = 'live letter ledger advance build could not arm its snapshot'
        try:
            db.complete_digest_job(job_id, status='failed', error=error)
        except Exception:
            pass
        raise RuntimeError(error)
    # OVERNIGHT HOLD (founder 2026-09-02): an automatic send finishing
    # between 9pm and 6am local parks for 06:00 instead of mailing at
    # 1am. Never overrides a freeze park. Fail-open = sends now.
    try:
        import overnight_hold as _onh
        _onh.maybe_park(sender, db, user, job_id,
                        trigger_source=job_trigger_source)
    except Exception as _onh_err:  # noqa: BLE001
        print(f"[overnight-hold] skipped (non-fatal): {_onh_err}")
    from oneshot_format import stamp_live_format
    stamp_live_format(sender)
    # The early check avoids wasting a full writer call when another job
    # already completed. The existing 2.0 path still needs this late check:
    # two jobs can overlap for minutes and both can pass the early read before
    # the first one writes digest_history. Advance builds park bytes instead
    # of sending, so their release CAS owns duplicate prevention separately.
    if (not _use_letter_ledger and _already_sent_recently(
            db, user_id, job_id, user_email,
            allow_repeat=allow_repeat)):
        return None
    success = sender.generate_and_send(
        recipient_emails, parsed, parsed.get('_email_count', 0))
    if not success:
        raise ValueError(
            f"Failed to send 2.0 digest to any recipient ({recipient_emails})")
    if _use_letter_ledger and not getattr(sender, '_freeze_parked', False):
        raise RuntimeError(
            'live letter ledger returned without storing its advance snapshot')
    print(f"[oneshot] LIVE output completed for {recipient_emails} "
          f"for {user_email}")
    # A parked freeze is not a delivered letter: close the job as
    # non-sending and skip the delivery bookkeeping below.
    if _finalize_freeze_park(db, job_id, sender):
        return parsed
    try:
        # A quiet-start placeholder is not a briefing; do not tick.
        if not getattr(sender, '_quiet_start_took_over', False):
            from lifecycle import note_founder_checkin_digest
            note_founder_checkin_digest(db, user)
    except Exception as _fc_err:
        print(f"[founder-checkin] note skipped: {_fc_err}")
    _finalize_digest_job(db, job_id, cleanup=True)
    return parsed


def dry_run_parse_titles(user_id: str, hours_back: int = 72,
                         max_emails: int = 12) -> dict:
    """SIDE-EFFECT-FREE parser title preview (QA only — NEVER call in the live
    digest path). Re-runs the parser on a user's recent kid-related emails and
    returns the titles it produces, so we can judge title *substance* on real
    mail. Provably write-free:
      * reads via the scanner's metadata / keyword-prefilter / full-fetch
        helpers (all guarded reads — no writes)
      * NEVER calls SmartScanner.scan() (marks emails processed) or
        _classify_emails (writes classification + learned-sender rows)
      * uses ClaudeParser._parse_batch (extraction only — none of the routing /
        learned-sender upserts that parse_emails performs)
      * sends nothing
    Returns {'email_count', 'items': [{type, raw_title, sanitized_title, kid,
    date, source_subject}]}. raw_title is straight from the parser (shows the
    PROMPT's effect on substance); sanitized_title applies the render-time
    cleanup on top.
    """
    config = load_config()
    db = Database()
    user = db.get_user(user_id)
    if not user:
        raise ValueError(f"User {user_id} not found")

    from auth import get_user_credentials
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f"No OAuth credentials for user {user_id} (re-auth needed)")
    gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)

    model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=user_id, db=db)
    # Read-only fetch + keyword pre-filter ONLY. Deliberately skip scan() and
    # _classify_emails so nothing is ever persisted.
    meta = scanner._fetch_email_metadata(hours_back) or []
    meta = scanner._exclude_own_emails(meta)
    auto_ids, _remaining = scanner._keyword_pre_filter(meta)
    kid_emails = scanner._fetch_full_emails(list(auto_ids)[:max_emails])
    if not kid_emails:
        return {'email_count': 0, 'items': []}

    known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
    prefs = db.get_user_priorities(user_id) or {}
    user_name = (user.get('display_name') or '').split()[0] if user.get('display_name') else None
    parser = ClaudeParser(
        model=model, user_name=user_name,
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=known_children,
        user_id=user_id, db=db,
        timezone=(user.get('timezone') or 'America/New_York'),
    )
    # Mirror the live parser: process in bounded batches so a heavy user's
    # emails never become one oversized synchronous Claude call (the cause of
    # the 502s — the worker timed out). Per-batch try/except so one bad batch
    # doesn't sink the whole preview.
    bsize = getattr(parser, 'batch_size', 10) or 10
    ev_all, act_all = [], []
    for i in range(0, len(kid_emails), bsize):
        chunk = kid_emails[i:i + bsize]
        try:
            b = parser._parse_batch(chunk) or {}
        except Exception as e:
            print(f"[parse-preview] batch {i // bsize} failed: {e}")
            continue
        ev_all.extend(b.get('events') or [])
        act_all.extend(b.get('action_items') or [])
    batch = {'events': ev_all, 'action_items': act_all}

    from digest_sender import DigestSender
    san = DigestSender._v2_sanitize_title
    items = []
    for ev in (batch.get('events') or []):
        rt = (ev.get('title') or '').strip()
        items.append({'type': 'event', 'raw_title': rt,
                      'sanitized_title': san(rt),
                      'kid': ev.get('child') or 'Family',
                      'date': ev.get('date') or '',
                      'source_subject': ev.get('source_subject') or ''})
    for a in (batch.get('action_items') or []):
        rt = (a.get('task') or '').strip()
        items.append({'type': 'action', 'raw_title': rt,
                      'sanitized_title': san(rt),
                      'kid': a.get('child') or 'Family',
                      'date': a.get('deadline') or '',
                      'source_subject': a.get('source_subject') or ''})
    return {'email_count': len(kid_emails), 'items': items}


# Synthesis "why" pass gate — FAIL-CLOSED allowlist while we validate the
# grounded "why" lines on real digests. Grow only after the founder + friendlies
# confirm the hit-rate/quality. "Off" is byte-identical to today.
SYNTHESIS_ALLOWLIST = {
    'alixgrosbard@gmail.com',
}

# Holistic A/B (2026-05-31): users who, alongside their NORMAL scheduled digest,
# also receive the NEW-system holistic briefing at their send time — so they can
# compare both in one sitting. Founder-only during the test. Fail-open: the
# extra briefing never affects the real digest that already shipped.
HOLISTIC_AB_EMAILS = set()  # PAUSED 2026-05-31: auto side-by-side OFF while we
# decide direction. The from-scratch generative briefing hallucinated (e.g.
# "RSVP via Greenvelope"), couldn't reliably attach dates (so past parties leaked
# with no date), bloated to 40+ items, and dropped the dismiss/see-email/edit
# buttons users actually use. Nothing auto-sends. Manual /admin/holistic-send
# still works for on-demand examples while we choose the path forward.

# Canonical assembly allowlist (2026-05-30). Gates the founder-first canonical
# engine: the single pass that, on the unified set, filters grade-mismatches,
# collapses every facet of one real thing into one row, suppresses a thing if
# any facet was dismissed, and ladders its source emails for the "why". "Off"
# (email not in this set) is byte-identical to today. This is the rollout dial,
# not a permanent gate — it ramps to all users after it's proven on the founder's
# real digest (shadow log -> friendlies -> all).
CANONICAL_FIXES_ALLOWLIST = {
    'alixgrosbard@gmail.com',
}
# Ramped to ALL users 2026-05-31 after founder validation + adversarial review.
# The frozenset above is PARKED for one-line rollback: set this flag back to
# False to re-gate to the allowlist. Fail-open is unchanged (the whole canonical
# block stays wrapped in try/except).
CANONICAL_FIXES_ALL_USERS = True


_COLLAPSE_STOPWORDS = {
    'school', 'grade', 'class', 'event', 'family', 'today', 'before', 'after',
    'please', 'return', 'complete', 'submit', 'register', 'reminder', 'about',
}


def _collapse_duplicate_actions_into_events(parsed_data: dict) -> dict:
    """Collapse an action / bring that is the SAME thing as an event (same day
    + a shared distinctive word) INTO that event — one row, not two. Fixes the
    pajama-party + transportation duplication (one real thing extracted as both
    an event AND an action). Keeps the EVENT (it has the date + calendar), and
    moves the action's grounded _why onto the event if the event has none.

    Conservative on purpose:
      - requires the SAME day AND a shared distinctive word, so two genuinely
        different topics from one email (the Selby contract vs the DOE form)
        are NOT merged together, and
      - a prerequisite action ("Sign permission slip" for a "Field trip")
        shares no distinctive word, so it is NOT collapsed.
    """
    import re as _re
    events = parsed_data.get('events') or []
    if not events:
        return parsed_data

    def _day(s):
        return (str(s or ''))[:10]

    def _toks(t):
        return {w for w in _re.findall(r'[a-z]{5,}', (t or '').lower())
                if w not in _COLLAPSE_STOPWORDS}

    def _same_thing(it_title, ev_title):
        a, e = _toks(it_title), _toks(ev_title)
        if not a or not e:
            return False
        if a & e:
            return True
        al, el = (it_title or '').lower(), (ev_title or '').lower()
        return any(w in el for w in a) or any(w in al for w in e)

    def _kid_ok(a, b):
        # 'unknown'/'both' are generic sentinels == 'family' (can't-tell /
        # whole-family). The parser now defaults the can't-tell case to
        # 'Unknown'; treat it as compatible so those rows still collapse.
        _generic = ('family', 'unknown', 'both', '')
        a, b = (a or 'family').lower(), (b or 'family').lower()
        return a == b or a in _generic or b in _generic

    for key, label, date_field in (('action_items', 'task', 'deadline'),
                                   ('items_to_bring', 'item', 'date_needed')):
        kept = []
        for it in (parsed_data.get(key) or []):
            it_day = _day(it.get(date_field))
            matched = None
            if it_day:
                for ev in events:
                    if (_day(ev.get('date')) == it_day
                            and _kid_ok(it.get('child'), ev.get('child'))
                            and _same_thing(it.get(label), ev.get('title'))):
                        matched = ev
                        break
            if matched is not None:
                if not matched.get('_why') and it.get('_why'):
                    matched['_why'] = it['_why']
                continue  # drop the duplicate representation
            kept.append(it)
        parsed_data[key] = kept
    return parsed_data


def _stamp_source_ids(batch_result: dict, batch: list) -> None:
    """Stamp item['gmail_id'] from source_email_num, mirroring the mapping
    parse_emails does (this matters because the dry-run calls _parse_batch
    directly, which does not stamp gmail_id). Used by the synthesis harness so
    each item can be grounded against its source email."""
    for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
        for item in (batch_result.get(key) or []):
            num = item.get('source_email_num')
            try:
                num = int(num)
            except (TypeError, ValueError):
                num = None
            src = None
            if num and 1 <= num <= len(batch):
                src = batch[num - 1]
            elif len(batch) == 1:
                src = batch[0]
            else:
                subj = (item.get('source_subject') or '').lower()
                if subj:
                    src = next((e for e in batch
                                if subj in (e.get('subject') or '').lower()), None)
            if not src and batch:
                src = batch[0]
            item['gmail_id'] = (src or {}).get('id', '')
            item['thread_id'] = (src or {}).get('threadId', '')


def dry_run_synthesis(user_id: str, hours_back: int = 72,
                      max_emails: int = 8) -> dict:
    """SIDE-EFFECT-FREE synthesis QA harness (no writes, no send). Read-only
    fetch + write-free batched _parse_batch (with source IDs stamped) +
    ClaudeParser.enrich_with_why. Returns each item with its grounded '_why'
    plus '_synthesis_stats' so we can measure the useful-why hit-rate on a
    user's REAL recent emails before shipping anything to a digest."""
    from auth import get_user_credentials
    config = load_config()
    db = Database()
    user = db.get_user(user_id)
    if not user:
        raise ValueError(f"User {user_id} not found")
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f"No OAuth credentials for user {user_id} (re-auth needed)")
    gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)
    model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=user_id, db=db)
    meta = scanner._fetch_email_metadata(hours_back) or []
    meta = scanner._exclude_own_emails(meta)
    auto_ids, _remaining = scanner._keyword_pre_filter(meta)
    kid_emails = scanner._fetch_full_emails(list(auto_ids)[:max_emails])
    if not kid_emails:
        return {'email_count': 0, 'items': [], 'stats': {}}

    known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
    prefs = db.get_user_priorities(user_id) or {}
    user_name = (user.get('display_name') or '').split()[0] if user.get('display_name') else None
    parser = ClaudeParser(
        model=model, user_name=user_name,
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=known_children,
        user_id=user_id, db=db,
        timezone=(user.get('timezone') or 'America/New_York'),
    )
    bsize = getattr(parser, 'batch_size', 10) or 10
    merged = {'events': [], 'action_items': [], 'items_to_bring': []}
    for i in range(0, len(kid_emails), bsize):
        chunk = kid_emails[i:i + bsize]
        try:
            b = parser._parse_batch(chunk) or {}
        except Exception as e:
            print(f"[synthesis-preview] batch {i // bsize} failed: {e}")
            continue
        _stamp_source_ids(b, chunk)
        for k in merged:
            merged[k].extend(b.get(k) or [])

    enriched = parser.enrich_with_why(merged, kid_emails)
    stats = enriched.get('_synthesis_stats', {})
    items = []
    for ev in (enriched.get('events') or []):
        items.append({'type': 'event', 'title': (ev.get('title') or '').strip(),
                      'kid': ev.get('child') or 'Family', 'date': ev.get('date') or '',
                      'why': ev.get('_why') or '', 'source_subject': ev.get('source_subject') or ''})
    for a in (enriched.get('action_items') or []):
        items.append({'type': 'action', 'title': (a.get('task') or '').strip(),
                      'kid': a.get('child') or 'Family', 'date': a.get('deadline') or '',
                      'why': a.get('_why') or '', 'source_subject': a.get('source_subject') or ''})
    for br in (enriched.get('items_to_bring') or []):
        items.append({'type': 'bring', 'title': (br.get('item') or '').strip(),
                      'kid': br.get('child') or 'Family', 'date': br.get('date_needed') or '',
                      'why': br.get('_why') or '', 'source_subject': br.get('source_subject') or ''})
    return {'email_count': len(kid_emails), 'stats': stats, 'items': items}


def dry_run_holistic_source(user_id: str, hours_back: int = 72,
                            max_emails: int = 30) -> dict:
    """READ-ONLY export of the RAW inputs a HOLISTIC briefing pass would reason
    over: the scanner-selected relevant emails (full bodies, capped) + the
    household state (kids/schools/grades/activities, dismissed titles, the local
    clock, the schedule). No parse, no enrich, no LLM, no writes, no send.

    This is the prototype harness for the 'reason over the whole context at once'
    approach — we export the same inputs the per-email pipeline consumes, then
    reason over them externally and compare the output to the current digest."""
    from auth import get_user_credentials
    config = load_config()
    db = Database()
    user = db.get_user(user_id)
    if not user:
        raise ValueError(f"User {user_id} not found")
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f"No OAuth credentials for user {user_id} (re-auth needed)")
    gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)
    model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=user_id, db=db)
    meta = scanner._fetch_email_metadata(hours_back) or []
    meta = scanner._exclude_own_emails(meta)
    auto_ids, _remaining = scanner._keyword_pre_filter(meta)
    full = scanner._fetch_full_emails(list(auto_ids)[:max_emails]) or []

    BODY_CAP = 3500
    emails = []
    for e in full:
        emails.append({
            'subject': (e.get('subject') or '')[:200],
            'from': (e.get('sender') or e.get('from') or '')[:160],
            'date': e.get('date') or e.get('internal_date') or '',
            'gmail_id': e.get('id') or '',
            'thread_id': e.get('threadId') or e.get('thread_id') or '',
            'body': (e.get('body') or e.get('snippet') or '')[:BODY_CAP],
        })

    children = [c for c in (db.get_user_children(user_id) or []) if c.get('name')]
    kids = [{
        'name': c.get('name'),
        'school': c.get('school') or '',
        'grade': c.get('current_grade') or c.get('grade') or '',
        'activities': c.get('activities') or [],
        'keywords': c.get('keywords') or [],
    } for c in children]
    try:
        dismissed = db.get_dismissed_titles(user_id)
    except Exception:
        dismissed = []
    tz = user.get('timezone') or 'America/New_York'
    try:
        import pytz
        now = datetime.now(pytz.timezone(tz))
    except Exception:
        now = datetime.now()
    return {
        'household': {
            'kids': kids,
            'dismissed_titles': (dismissed or [])[:200],
            'timezone': tz,
            'digest_time': user.get('digest_time') or '07:00',
            'now_local': now.strftime('%A %Y-%m-%d %H:%M %Z'),
            'user_first_name': ((user.get('display_name') or '').split()[0]
                                if user.get('display_name') else ''),
        },
        'email_count': len(emails),
        'emails': emails,
    }


def _clean_email_text(body: str, cap: int = 3500) -> str:
    """Strip HTML/CSS so the REAL content (a Paperless Post invite's date/time/
    address, buried under <head> CSS) survives the cap — the truncation that
    starved the first prototype."""
    if not body:
        return ''
    import html as _html
    t = re.sub(r'(?is)<(style|script|head)\b.*?</\1>', ' ', body)
    t = re.sub(r'(?s)<[^>]+>', ' ', t)
    t = _html.unescape(t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t[:cap]


_NUNITO = 'Nunito,Helvetica,Arial,sans-serif'
_FRAUNCES = 'Fraunces,Georgia,serif'


def _wrap_holistic_brand(body: str) -> str:
    """Wrap the model's semantic HTML in the brand, with INLINE styles only.
    Gmail strips <style> blocks + class selectors, so the first cut rendered as
    unstyled raw HTML ('weird format'). The existing digest uses inline styles
    for exactly this reason; we match that. Deterministic — re-styles each tag
    the model emits (h1/h2/p/ul/li/strong + the .why span)."""
    b = body or ''
    b = re.sub(r'<h1\b[^>]*>',
               f'<h1 style="font-family:{_FRAUNCES};font-weight:600;font-size:24px;'
               'color:#E8726A;line-height:1.2;margin:0 0 8px 0;">', b)
    b = re.sub(r'<h2\b[^>]*>',
               f'<h2 style="font-family:{_NUNITO};font-size:12px;font-weight:800;'
               'text-transform:uppercase;letter-spacing:2px;color:#E8726A;'
               'margin:22px 0 8px 0;">', b)
    b = re.sub(r'<p\b[^>]*>',
               f'<p style="font-family:{_NUNITO};font-size:15px;line-height:1.55;'
               'color:#2b2b30;margin:0 0 10px 0;">', b)
    b = re.sub(r'<ul\b[^>]*>',
               '<ul style="margin:0 0 12px 0;padding:0;list-style:none;">', b)
    b = re.sub(r'<li\b[^>]*>',
               f'<li style="font-family:{_NUNITO};font-size:15px;line-height:1.5;'
               'color:#2b2b30;margin:0 0 12px 0;padding:0 0 0 14px;'
               'border-left:3px solid #E4DCD0;">', b)
    b = re.sub(r'<strong\b[^>]*>',
               '<strong style="color:#1a1a1f;font-weight:800;">', b)
    b = re.sub(r'<span\b[^>]*class=["\']?why["\']?[^>]*>',
               f'<span style="display:block;font-family:{_NUNITO};font-size:13px;'
               'color:#6b6b73;margin-top:4px;">', b)
    return (
        f'<div style="background:#FDF8F3;padding:26px 20px;font-family:{_NUNITO};">'
        '<div style="max-width:600px;margin:0 auto;">'
        f'<div style="font-family:{_FRAUNCES};font-size:18px;margin-bottom:6px;">'
        '<span style="color:#4A7AE5;font-weight:600;">Daily</span>'
        '<span style="color:#E8726A;font-weight:600;">Nest</span></div>'
        f'<div style="font-family:{_NUNITO};font-size:11px;font-weight:800;'
        'color:#8a8a93;text-transform:uppercase;letter-spacing:1.5px;'
        'margin-bottom:16px;">New system &mdash; preview</div>'
        + b + '</div></div>'
    )


# ---- Holistic-briefing completeness helpers (shared by the store
# serialization and the conservation tripwire). Deterministic + unit-testable.
# Wrong-grade / adult-calendar noise, applied to ALL roster rows (even
# kid-attributed) so a mis-tagged "Jack | 5th Grade Graduation" or a
# "Lucie | ...Legacy Concert" never enters the must-show floor.
_HB_NOISE = re.compile(
    r'(?i)(\b(2nd|3rd|4th|5th|6th|7th|8th|9th|10th|11th|12th)\s*grade\b'
    r'|college night|\bprimary\b|primaries|symphony|concert|conducts'
    r'|music performance|transition night|mathy|\belection\b)')
# "Nth Birthday" / "birthday party" / "birthday celebration" is the child's
# AGE, not a grade — overrides _HB_NOISE so friend-party invites stay must-show.
_HB_PARTY = re.compile(
    r'(?i)(\b\d+(st|nd|rd|th)\s*birthday\b|birthday party|birthday celebration)')
# Family-logistics that genuinely affect the parent's day. No unanchored "bus"
# token (it false-matched "Selby bus routes contract deadline").
_HB_LOGIS = re.compile(
    r'(?i)(early dismissal|closing assembly|pajama|last day of school)')


def _hb_is_noise(title: str) -> bool:
    t = title or ''
    return bool(_HB_NOISE.search(t)) and not _HB_PARTY.search(t)


def _hb_days_until(when, now_date):
    """Days from now_date to the ISO date prefix in `when`. None if unparseable."""
    try:
        from datetime import date as _date
        w = (when or '')[:10]
        return (_date(int(w[:4]), int(w[5:7]), int(w[8:10])) - now_date).days
    except Exception:
        return None


def _hb_is_family_must_show(title: str) -> bool:
    """A Family-tagged row is a guaranteed must-show ONLY if it carries a
    high-salience attending-party or parent-logistics signal AND is not
    wrong-grade/adult noise. Deliberately narrow."""
    t = title or ''
    if _hb_is_noise(t):
        return False
    return bool(_HB_PARTY.search(t) or _HB_LOGIS.search(t))


# Age-based friend-party attribution helpers now live in attribution_rules.py
# (single source of truth — also used at parse time by apply_attribution_rules).
# Re-exported here under the historical _hb_ names for the holistic code paths.
from attribution_rules import (
    _grade_to_age_range as _hb_grade_to_age_range,
    _party_age as _hb_party_age,
    _infer_party_kid as _hb_infer_party_kid,
)


def _hb_toks(s):
    """Lowercase alphanumeric token set of an HTML/text string."""
    import html as _html
    s = re.sub(r'<[^>]+>', ' ', s or '')
    s = _html.unescape(s).lower()
    return set(re.findall(r"[a-z0-9']+", s))


def _hb_conservation_append(body_html, roster, tasks, dismissed, now_date):
    """Deterministic completeness floor: the model can NEVER silently drop a
    near-term kid event or open task. Build MUST_SHOW (within 14d, kid-attributed
    OR a genuine Family logistics/party row OR an open task; never a noise/
    wrong-grade row), drop anything whose topic matches a dismissed title (honors
    'dismiss means dismiss'), fuzzy-check each against the emitted HTML, and
    append only the genuinely missing ones under ALSO THIS WEEK. Pure + testable;
    returns the (possibly augmented) body_html."""
    from canonical_assembly import matches_dismissed_topic as _matches_dismissed
    import html as _html

    emitted = _hb_toks(body_html)

    def _present(title):
        ct = {w for w in _hb_toks(title) if len(w) > 2}
        if len(ct) < 2:
            return True  # too short to judge; never spam a duplicate
        return len(ct & emitted) >= max(2, int(round(len(ct) * 0.6)))

    must = []  # (child, title, when)
    for r in (roster or []):
        if _hb_is_noise(r.get('t') or ''):
            continue
        d = _hb_days_until(r.get('w') or '', now_date)
        if d is None or not (-3 <= d <= 14):
            continue
        if r.get('kid') or _hb_is_family_must_show(r.get('t') or ''):
            must.append((r.get('c') or 'Family', r.get('t') or '', r.get('w') or ''))
    for t in (tasks or []):
        when = t.get('w') or ''
        d = _hb_days_until(when, now_date) if when else 0
        if d is not None and -3 <= d <= 14 and not _hb_is_noise(t.get('t') or ''):
            tc = (t.get('c') or 'Family').strip().lower()
            if t.get('kid') or tc in ('family', 'both', 'unknown', ''):
                must.append((t.get('c') or 'Family', t.get('t') or '', when))

    missing, seen = [], set()
    for child, title, when in must:
        if not title:
            continue
        if _matches_dismissed(title, dismissed or []):
            continue  # never resurface a dismissed item
        if _present(title):
            continue
        core = ' '.join(sorted(_hb_toks(title)))
        if not core or core in seen:
            continue
        seen.add(core)
        missing.append((child, title, when))

    if missing:
        lis = []
        for child, title, when in missing:
            wlabel = f" · {when}" if when else ''
            lis.append(f'<li><strong>{_html.escape(title)}</strong>'
                       f'<span class="why">{_html.escape(str(child))}'
                       f'{_html.escape(wlabel)}</span></li>')
        body_html += ('<h2>ALSO THIS WEEK</h2><ul>' + ''.join(lis) + '</ul>')
        print(f"[holistic] conservation tripwire appended {len(missing)} "
              f"dropped must-show item(s)")
    return body_html


def _hb_conserve_items(items, roster, tasks, dismissed, now_date):
    """Item-level completeness floor for the structured render. Guarantees every
    within-14d must-show roster event / open task is represented among `items`;
    appends any genuinely missing one (never a noise/wrong-grade/dismissed item).
    Operates on the structured item list (cleaner than HTML token matching).
    Returns the (possibly augmented) items list."""
    from canonical_assembly import matches_dismissed_topic as _md
    emitted = [_hb_toks(it.get('title') or '') for it in items]

    def present(title):
        ct = {w for w in _hb_toks(title) if len(w) > 2}
        if len(ct) < 2:
            return True
        for et in emitted:
            if len(ct & et) >= max(2, int(round(len(ct) * 0.6))):
                return True
        return False

    must = []  # (kid, title, when)
    for r in (roster or []):
        if _hb_is_noise(r.get('t') or ''):
            continue
        d = _hb_days_until(r.get('w') or '', now_date)
        if d is None or not (-3 <= d <= 14):
            continue
        if r.get('kid') or _hb_is_family_must_show(r.get('t') or ''):
            must.append((r.get('c') or 'Family', r.get('t') or '', r.get('w') or ''))
    for t in (tasks or []):
        when = t.get('w') or ''
        d = _hb_days_until(when, now_date) if when else 0
        if d is not None and -3 <= d <= 14 and not _hb_is_noise(t.get('t') or ''):
            tc = (t.get('c') or 'Family').strip().lower()
            if t.get('kid') or tc in ('family', 'both', 'unknown', ''):
                must.append((t.get('c') or 'Family', t.get('t') or '', when))

    seen = set()
    for kid, title, when in must:
        if not title or _md(title, dismissed or []):
            continue
        if present(title):
            continue
        core = ' '.join(sorted(_hb_toks(title)))
        if core in seen:
            continue
        seen.add(core)
        items.append({'kid': kid, 'title': title, 'when': when, 'why': '', 'urgent': False})
        emitted.append(_hb_toks(title))
    return items


# Per-kid pill colors, assigned by registration order (data-driven, not hardcoded
# to one household). Drawn from the brand category-pill tints.
_HB_PILL_PALETTE = [('#DCE7FB', '#3565C7'), ('#F4EFDA', '#8A6914'),
                    ('#E6F1ED', '#2D6A4F'), ('#F4E6EE', '#8B4A6B')]
_HB_PILL_NEUTRAL = ('#F8F0E6', '#8A8A94')


def _render_holistic_email(data, children, now_dt, first=''):
    """Render the model's STRUCTURED items into the brand-compliant, soonest-first,
    skimmable email (Gmail-safe inline-styled tables). Presentation lives HERE, not
    in the model, so brand fidelity + the title-dominant hierarchy are guaranteed
    every send. data = {headline, headline_emphasis, intro, items:[{kid,title,when,
    why,urgent}]}. Buckets are computed from each item's date in the user's tz."""
    import html as _html
    NUN = 'Nunito,Helvetica,Arial,sans-serif'
    FRA = 'Fraunces,Georgia,serif'
    pill_map = {}
    for i, c in enumerate(children or []):
        nm = (c.get('name') or '').strip().lower()
        if nm:
            pill_map[nm] = _HB_PILL_PALETTE[i % len(_HB_PILL_PALETTE)]

    def esc(s):
        return _html.escape(str(s or ''))

    def pill(kid):
        bg, fg = pill_map.get((kid or '').strip().lower(), _HB_PILL_NEUTRAL)
        label = kid if (kid and str(kid).strip()) else 'Family'
        return ('<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td style="font-family:{NUN};font-size:11px;font-weight:800;letter-spacing:0.6px;'
                f'text-transform:uppercase;color:{fg};background-color:{bg};border-radius:11px;'
                f'padding:3px 10px;">{esc(label)}</td></tr></table>')

    def datelabel(when):
        try:
            from datetime import date as _d
            w = (when or '')[:10]
            return _d(int(w[:4]), int(w[5:7]), int(w[8:10])).strftime('%a %b %-d')
        except Exception:
            return ''

    now_date = now_dt.date()
    buckets = {'today': [], 'tomorrow': [], 'this_week': [], 'looking_ahead': []}
    for it in (data.get('items') or []):
        when = it.get('when') or ''
        d = _hb_days_until(when, now_date) if when else None
        if d is None:
            key = 'this_week'        # undated open tasks/RSVPs
        elif d < 0:
            continue                 # past — drop
        elif d == 0:
            key = 'today'
        elif d == 1:
            key = 'tomorrow'
        elif d <= 7:
            key = 'this_week'
        elif d <= 31:
            key = 'looking_ahead'
        else:
            continue          # beyond the ~1-month briefing horizon; still
                              # tracked in the store, surfaces as it nears.
        buckets[key].append(it)
    buckets['today'].sort(key=lambda it: 0 if it.get('urgent') else 1)

    def eyebrow(label):
        return (f'<tr><td style="padding:30px 8px 10px 8px;font-family:{NUN};font-size:12px;'
                'font-weight:800;letter-spacing:2.4px;text-transform:uppercase;color:#E8726A;">'
                f'{label}</td></tr>')

    def spotlight(it):
        why = it.get('why') or ''
        return ('<tr><td style="padding:0 8px 12px 8px;">'
                '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
                'style="background-color:#FFFFFF;border:1px solid #E4DCD0;border-radius:14px;'
                'border-left:4px solid #E8726A;"><tr><td style="padding:18px 20px;">'
                + pill(it.get('kid'))
                + f'<div style="font-family:{FRA};font-size:21px;line-height:1.25;font-weight:700;'
                f'color:#1A1A1F;padding-top:11px;">{esc(it.get("title"))}</div>'
                + (f'<div style="font-family:{NUN};font-size:13px;line-height:1.55;font-weight:500;'
                   f'color:#8A8A94;padding-top:6px;">{esc(why)}</div>' if why else '')
                + '</td></tr></table></td></tr>')

    def row(it, last, show_date):
        why = it.get('why') or ''
        dl = datelabel(it.get('when')) if show_date else ''
        border = '' if last else 'border-bottom:1px solid #E4DCD0;'
        out = f'<tr><td style="padding:16px 18px;{border}">'
        if dl:
            out += (f'<div style="font-family:{NUN};font-size:11px;font-weight:800;'
                    f'letter-spacing:0.8px;text-transform:uppercase;color:#8A8A94;'
                    f'padding-bottom:7px;">{esc(dl)}</div>')
        out += pill(it.get('kid'))
        out += (f'<div style="font-family:{NUN};font-size:17px;line-height:1.3;font-weight:800;'
                f'color:#1A1A1F;padding-top:9px;">{esc(it.get("title"))}</div>')
        if why:
            out += (f'<div style="font-family:{NUN};font-size:13px;line-height:1.5;font-weight:500;'
                    f'color:#8A8A94;padding-top:4px;">{esc(why)}</div>')
        out += '</td></tr>'
        return out

    def card_group(rows_html):
        return ('<tr><td style="padding:0 8px 4px 8px;"><table role="presentation" width="100%" '
                'cellpadding="0" cellspacing="0" border="0" style="background-color:#FFFFFF;'
                'border:1px solid #E4DCD0;border-radius:14px;">' + rows_html + '</table></td></tr>')

    P = []
    P.append('<div style="margin:0;padding:0;background-color:#FDF8F3;">'
             '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
             'style="background-color:#FDF8F3;"><tr><td align="center" style="padding:24px 12px 40px 12px;">'
             '<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" '
             'style="width:600px;max-width:600px;">')
    # wordmark
    P.append(f'<tr><td style="padding:8px 8px 22px 8px;font-family:{FRA};font-size:24px;font-weight:700;'
             'letter-spacing:-0.2px;"><span style="color:#4A7AE5;">Daily</span>'
             '<span style="color:#E8726A;">Nest</span></td></tr>')
    # eyebrow + hero
    P.append(f'<tr><td style="padding:0 8px 6px 8px;font-family:{NUN};font-size:12px;font-weight:800;'
             'letter-spacing:2.4px;text-transform:uppercase;color:#E8726A;">'
             f'{esc(now_dt.strftime("%A briefing"))} &middot; {esc(now_dt.strftime("%b %-d"))}</td></tr>')
    headline = data.get('headline') or (f'Your week ahead, {first}.' if first else 'Your week ahead.')
    emph = data.get('headline_emphasis') or "Here's what's coming."
    P.append(f'<tr><td style="padding:0 8px 10px 8px;font-family:{FRA};font-size:32px;line-height:1.18;'
             f'font-weight:600;color:#E8726A;">{esc(headline)} '
             f'<i style="color:#4A7AE5;font-style:italic;">{esc(emph)}</i></td></tr>')
    if data.get('intro'):
        P.append(f'<tr><td style="padding:0 8px 26px 8px;font-family:{NUN};font-size:15px;line-height:1.5;'
                 f'color:#4A4A52;font-weight:500;">{esc(data.get("intro"))}</td></tr>')

    any_section = False
    # TODAY
    today = buckets['today']
    if today:
        any_section = True
        urgent = [it for it in today if it.get('urgent')]
        rest = [it for it in today if not it.get('urgent')]
        P.append(eyebrow('Today &middot; action needed' if urgent else 'Today'))
        for it in urgent:
            P.append(spotlight(it))
        if rest:
            P.append(card_group(''.join(row(it, i == len(rest) - 1, False) for i, it in enumerate(rest))))
    # TOMORROW
    tom = buckets['tomorrow']
    if tom:
        any_section = True
        tom_lbl = (now_dt + timedelta(days=1)).strftime('%a %b %-d')
        P.append(eyebrow(f'Tomorrow &middot; {esc(tom_lbl)}'))
        P.append(card_group(''.join(row(it, i == len(tom) - 1, False) for i, it in enumerate(tom))))
    # THIS WEEK / LOOKING AHEAD (show per-item date)
    for key, label in [('this_week', 'This week'), ('looking_ahead', 'Looking ahead')]:
        its = sorted(buckets[key], key=lambda it: (it.get('when') or '9999'))
        if not its:
            continue
        any_section = True
        P.append(eyebrow(label))
        P.append(card_group(''.join(row(it, i == len(its) - 1, True) for i, it in enumerate(its))))

    if not any_section:
        P.append(f'<tr><td style="padding:8px;font-family:{NUN};font-size:15px;color:#4A4A52;">'
                 "You're all clear for the week. Enjoy it.</td></tr>")
    # footer
    P.append(f'<tr><td style="padding:30px 8px 0 8px;font-family:{NUN};font-size:12px;color:#8A8A94;">'
             'New system preview &middot; '
             '<a href="https://dailynest.io/dashboard" style="color:#4A7AE5;text-decoration:none;">'
             'Open dashboard</a></td></tr>')
    P.append('</table></td></tr></table></div>')
    return ''.join(P)


def generate_holistic_briefing(user_id: str, hours_back: int = 240,
                               max_emails: int = 30, model: str = None,
                               refetch_cap: int = 12) -> dict:
    """The 'new system': ONE model reasons over the full relevant context to
    produce a Google-style briefing. Inputs = clean recent emails (HTML stripped)
    + the durable upcoming-event store (with re-fetched source content for events
    learned long ago, so cross-email linking works) + household state + the clock.
    Returns the briefing as wrapped HTML. Read-only; the caller decides to send."""
    from auth import get_user_credentials
    config = load_config()
    db = Database()
    user = db.get_user(user_id)
    if not user:
        raise ValueError(f"User {user_id} not found")
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f"No OAuth credentials for {user_id}")
    gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)
    model = model or config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=user_id, db=db)
    meta = scanner._exclude_own_emails(scanner._fetch_email_metadata(hours_back) or [])
    auto_ids, _rem = scanner._keyword_pre_filter(meta)
    full = scanner._fetch_full_emails(list(auto_ids)[:max_emails]) or []
    recent_ids = {e.get('id') for e in full if e.get('id')}
    recent = [{
        'subject': (e.get('subject') or '')[:200],
        'from': (e.get('sender') or e.get('from') or '')[:160],
        'date': e.get('date') or e.get('internal_date') or '',
        'text': _clean_email_text(e.get('body') or e.get('snippet') or ''),
    } for e in full]

    # The upcoming-event ROSTER + EXCERPTS + OPEN TASKS are built below, after
    # the clock + kid roster are known. A compact roster that can never be
    # truncated replaces the old json.dumps(store)[:18000] that front-loaded
    # ~2.2k-char excerpts and silently cut everything past ~7 days out.

    children = [c for c in (db.get_user_children(user_id) or []) if c.get('name')]
    kids = [f"{c.get('name')} (school: {c.get('school') or '?'}, grade: "
            f"{c.get('current_grade') or c.get('grade') or '?'}, activities: "
            f"{', '.join(str(a) for a in (c.get('activities') or [])) or 'none'})"
            for c in children]
    try:
        dismissed = (db.get_dismissed_titles(user_id) or [])[:200]
    except Exception:
        dismissed = []
    tz = user.get('timezone') or 'America/New_York'
    try:
        import pytz
        now = datetime.now(pytz.timezone(tz))
    except Exception:
        now = datetime.now()
    first = ((user.get('display_name') or '').split()[0]
             if user.get('display_name') else '')

    import json as _json

    # Build the upcoming-event ROSTER (always sent WHOLE — structurally
    # impossible to truncate a near-term kid row) + a SEPARATE, tightly-budgeted
    # EXCERPTS block keyed by roster index, + the durable OPEN TASKS block.
    kid_names = {(c.get('name') or '').strip().lower() for c in children}
    # USER_LOCAL_AS_OF (default OFF): anchor the durable reads on the PARENT's
    # local day, not the server's UTC day (`tz` is the same value `now` above
    # was built from). OFF -> None -> the getters keep using date('now'),
    # byte-identical. NOTE: this path is NOT a customer send today — the only
    # automated caller of generate_holistic_briefing is gated on
    # HOLISTIC_AB_EMAILS, which is empty (paused 2026-05-31), so this reaches
    # admin endpoints only. Gated anyway: same defect class, and the gate keeps
    # it correct if the A/B ever resumes.
    _as_of = _user_local_as_of(tz)
    events = db.get_week_ahead_events(user_id, as_of=_as_of) or []  # dismissed-excluded, deduped, child-filtered, chrono
    roster = []
    _excerpt_cands = []  # (priority, n, source_email_id)
    for n, ev in enumerate(events):
        when = ev.get('start_time') or ''
        child = ev.get('child_name') or 'Family'
        is_kid = child.strip().lower() in kid_names
        d = _hb_days_until(when, now.date()) if when else None
        within14 = (d is not None and -3 <= d <= 14)
        roster.append({'n': n, 't': ev.get('title') or '', 'w': when,
                       'c': child, 'kid': is_kid})
        sid = ev.get('source_email_id') or ''
        if sid and sid not in recent_ids:
            pr = (0 if (within14 and is_kid and not _hb_is_noise(ev.get('title') or ''))
                  else 1 if within14 else 2)
            _excerpt_cands.append((pr, n, sid))
    roster_json = _json.dumps(roster, separators=(',', ':'))
    # Safety valve only (founder store measures ~6.6k). If ever huge, drop the
    # furthest-out (>14d) Family rows first — never a within-14d or kid row.
    if len(roster_json) > 40000:
        roster = [r for r in roster
                  if (r['kid'] or (_hb_days_until(r['w'], now.date()) or 99) <= 14)]
        roster_json = _json.dumps(roster, separators=(',', ':'))[:40000]
    # Excerpts: nearest-kid-first, each capped small, joined cap well under the
    # roster's headroom so the roster is structurally safe from displacement.
    _excerpt_cands.sort(key=lambda x: x[0])
    excerpts = []
    _refetched = 0
    for _pr, _n, _sid in _excerpt_cands:
        if _refetched >= refetch_cap:
            break
        try:
            em = gmail_client._get_email_details(_sid)
            if em:
                _x = _clean_email_text(em.get('body') or em.get('snippet') or '', cap=700)
                if _x:
                    excerpts.append({'n': _n, 'x': _x})
                    _refetched += 1
        except Exception:
            pass
    excerpts_json = _json.dumps(excerpts, separators=(',', ':'))[:9000]
    # Durable OPEN tasks — never fed to the new system before, so deadline-bound
    # to-dos (e.g. a recital costume) had no path in.
    _open_tasks = db.get_open_action_items(user_id, as_of=_as_of) or []
    tasks = []
    for _i, a in enumerate(_open_tasks):
        _tc = a.get('child_name') or 'Family'
        tasks.append({'at': f'a{_i}', 't': a.get('task') or '',
                      'w': a.get('deadline') or '',
                      'c': _tc, 'kid': _tc.strip().lower() in kid_names})
    tasks_json = _json.dumps(tasks, separators=(',', ':'))[:6000]
    store = roster  # keep store_count meaningful in the return dict

    prompt = (
        "You are composing a working parent's daily email briefing from their "
        "kid-related inbox. Reason over the WHOLE set of context below at once — "
        "do not treat emails in isolation.\n\n"
        f"PARENT: {first or 'the parent'}\n"
        f"LOCAL TIME NOW: {now.strftime('%A %Y-%m-%d %H:%M %Z')}\n"
        f"KIDS: {kids}\n\n"
        "RULES:\n"
        "1. GROUP related items (one school's RSVPs together; an event + its prep/"
        "waiver/bring as ONE thing).\n"
        "2. LINK across emails + the saved-events store: if a waiver/receipt/"
        "confirmation refers to an event described elsewhere, state the REAL event "
        "(e.g. 'waiver for <kids>' attendance at <party> at <time>, <address>'), not "
        "the vendor's product name.\n"
        "3. Keep PRECISE details verbatim: exact times, dates, addresses, deadlines, "
        "amounts, and WHICH child. Use the saved-events store for things learned long "
        "ago (their source_excerpt has the detail).\n"
        "4. ATTRIBUTE to the right child by school/activities. An all-school notice "
        "from a school where only ONE kid is enrolled is THAT kid's; a thing affecting "
        "kids at different schools is 'Family'.\n"
        "5. TIME-AWARE vs LOCAL TIME NOW: never present an already-passed event as "
        "upcoming; something earlier today is past. Lead with what's still ahead.\n"
        "6. RESPECT DISMISSALS as FINAL: do NOT include anything whose topic matches a "
        "DISMISSED title. Never resurface a dismissed item.\n"
        "7. FILTER NOISE: drop other families' forwarded mail for schools none of these "
        "kids attend, pure marketing, and newsletters with nothing actionable.\n"
        "8. PRIORITIZE most time-sensitive first. Add a short grounded why (one line, "
        "facts only) and an effort estimate where useful.\n"
        "9. COMPLETENESS FOR THE NEXT 14 DAYS: every ROSTER or TASK row marked "
        "kid:true, and every row dated within the next 14 days that clearly affects "
        "one of THESE kids or the parent's day (pickup/dismissal logistics, a party "
        "one of these kids attends, a registered-activity recital/start, a signed-form "
        "deadline), MUST appear somewhere. A Family-tagged row naming a grade these "
        "kids are NOT in (2nd/3rd/4th/5th/7th/11th grade, etc.) or another school "
        "these kids do not attend is NOT theirs: DROP it even if dated soon. An 'Nth "
        "Birthday' / 'birthday party' is the child's AGE, never a grade: keep it as an "
        "attending-kid party. You may still drop pure adult/marketing rows (concert "
        "series, primaries) even if dated soon.\n"
        "VOICE: calm capable friend, short sentences, contractions, no emojis, no "
        "em-dashes, no corporate/AI buzzwords.\n\n"
        "OUTPUT: ONLY a JSON object (no prose, no markdown fence) with keys:\n"
        f"  headline: a warm Fraunces hero phrase, e.g. \"Your week ahead, {first or 'there'}.\"\n"
        "  headline_emphasis: the upbeat second phrase, e.g. \"Here's what's coming.\"\n"
        "  intro: ONE short sentence framing the week.\n"
        "  items: an array. Each item = {kid, title, when, why, urgent}.\n"
        "    - kid: exactly one of the registered kid names above, or \"Family\". For a "
        "friend's 'Nth birthday' party, pick the registered child whose age (Pre-K~4, "
        "K~5, grade g ~ g+6) best matches N; if none clearly matches, use \"Family\".\n"
        "    - title: a SHORT scannable headline noun phrase, with the key time folded in "
        "(e.g. \"Mia's 7th birthday party, 4 to 5:30pm\"). NO trailing context here.\n"
        "    - when: the event/deadline date as YYYY-MM-DD (or \"\" if truly undated).\n"
        "    - why: ONE short secondary sentence (facts only: place, what to bring, "
        "deadline nuance, effort). This renders smaller and muted beneath the title.\n"
        "    - urgent: true ONLY for something that needs action TODAY.\n"
        "  Do NOT group by kid and do NOT bucket by time yourself — emit a flat items "
        "list; the renderer orders by date. One real thing = one item (group its prep/"
        "waiver/bring into that item's why).\n\n"
        f"DISMISSED TITLES (never show these): {_json.dumps(dismissed)[:6000]}\n\n"
        "UPCOMING EVENTS ROSTER (complete and authoritative; treat nothing outside "
        "this or RECENT EMAILS as upcoming. Each row: n=id, t=title, w=when, c=child, "
        f"kid=is-one-of-these-kids): {roster_json}\n\n"
        "EXCERPTS (extra source detail; x belongs to the roster row whose n matches; "
        f"use for the exact time/address/which-child): {excerpts_json}\n\n"
        "OPEN TASKS (durable to-dos; at=id, t=task, w=deadline, c=child, kid=flag; "
        f"treat like roster rows and group each with the event it preps): {tasks_json}\n\n"
        f"RECENT RELEVANT EMAILS: {_json.dumps(recent)[:90000]}"
    )

    import llm_client as _llm
    client = _llm.make_client(timeout=_llm.client_timeout(120.0))
    resp = client.messages.create(model=model, max_tokens=4000,
                                  messages=[{'role': 'user', 'content': prompt}])
    try:
        from claude_usage import log as _log
        _log(resp, caller='holistic_briefing', model=model, user_id=user_id)
    except Exception:
        pass
    raw = _llm.response_text(resp).strip()
    # Strip a stray markdown/code fence if the model added one, then parse JSON.
    raw = re.sub(r'^```[a-z]*\n?|\n?```$', '', raw).strip()
    try:
        data = _json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get('items'), list):
            raise ValueError('unexpected briefing JSON shape')
    except Exception as _pe:
        print(f"[holistic] JSON parse failed ({_pe}); fail-soft to floor-only render")
        data = {'headline': (f'Your week ahead, {first}.' if first else 'Your week ahead.'),
                'headline_emphasis': "Here's what's coming.", 'intro': '', 'items': []}

    items = data.get('items') or []
    # Age-based friend-party attribution: override a generic 'Family' party to the
    # closest-aged registered kid (Mia's 7th -> Jack). Deterministic + reliable.
    for it in items:
        k = (it.get('kid') or '').strip().lower()
        if k in ('', 'family', 'both', 'unknown'):
            guess = _hb_infer_party_kid(it.get('title') or '', children)
            if guess:
                it['kid'] = guess
    # Deterministic completeness floor on the structured items.
    try:
        items = _hb_conserve_items(items, roster, tasks, dismissed, now.date())
    except Exception as _twe:
        print(f"[holistic] item conservation skipped (non-fatal): {_twe}")
    data['items'] = items

    rendered = _render_holistic_email(data, children, now, first)

    usage = getattr(resp, 'usage', None)
    in_tok = getattr(usage, 'input_tokens', 0) or 0
    out_tok = getattr(usage, 'output_tokens', 0) or 0
    return {
        'briefing_html': rendered,
        'inner_html': rendered,
        'model': model,
        'email_count': len(recent),
        'store_count': len(store),
        'refetched': _refetched,
        'item_count': len(items),
        'input_tokens': in_tok,
        'output_tokens': out_tok,
    }


def _date_auth_of(ev):
    """The DATE-provenance tier of a parsed event dict (3=parent-guide-grounded,
    2=confirmation/reschedule, 1=original), stamped onto pending_events at persist
    time so the entity date-reconciliation can pick the authoritative date when an
    entity's sources disagree. Computed from the parse breadcrumbs (which exist
    only in-memory). Fail-safe to None (-> read as original): never block a persist.
    """
    try:
        from date_authority import date_authority as _date_authority
        return _date_authority(ev if isinstance(ev, dict) else {})
    except Exception:
        return None


def _undated_event_persist_enabled() -> bool:
    """UNDATED_EVENT_PERSIST (default OFF) — see
    database.undated_event_persist_enabled for the full class writeup. Read at
    call time; fail-open to OFF (today's behavior) so a bad import can never
    change what gets persisted."""
    try:
        from database import undated_event_persist_enabled
        return undated_event_persist_enabled()
    except Exception:
        return False


def _log_date_stripped_events(db, user_id, user_email, parsed_data):
    """HALF C — the durable counter for the date-stripped class.

    There was NO counter for this at all: date_provenance.py and main.py never
    called log_quality_event, so guard-stripped events had been happening
    fleet-wide with zero measurement (the hub had to proxy it off dateless
    child_history rows). One write point instead of four, because all FOUR
    producers converge on the same in-memory shape — a dict in
    parsed_data['events'] / ['_hidden_events'] carrying `_date_stripped`:

      (a) date_provenance.strip_guessed_dates            (DATE_PROVENANCE_ENABLED)
      (b) date_provenance.demote_implausible_session_dates (SESSION_START_WEEKEND_ABSTAIN)
      (c) claude_parser._strip_fabricated_transport_dates  (ungated, fleet-wide)
      (d) claude_parser wrong-session guard                (CAMP_SESSION_SAFE_DATE)

    Each stamps `_date_stripped_by` so `detail` names the producer. Runs
    UNGATED and BEFORE the persist loop on purpose: we have to be able to size
    the class from the DB while UNDATED_EVENT_PERSIST is still off, which is
    the whole point of shipping a counter. Pure write, no output effect,
    fail-soft."""
    try:
        rows = []
        for _key in ('events', '_hidden_events'):
            for _e in (parsed_data.get(_key) or []):
                if isinstance(_e, dict) and _e.get('_date_stripped'):
                    rows.append((_key, _e))
        for _key, _e in rows:
            producer = (_e.get('_date_stripped_by') or 'unknown').strip()
            title = ((_e.get('title') or '') or 'Event').strip()[:120]
            db.log_quality_event(
                user_id=user_id, user_email=user_email,
                kind='date_stripped',
                detail=f'{producer}|{_key}|{title}',
                severity=None)
        if rows:
            print(f"[date-stripped] uid={user_id} count={len(rows)} "
                  f"persist_flag={'on' if _undated_event_persist_enabled() else 'off'}")
    except Exception as e:                            # noqa: BLE001 — fail-soft
        print(f"[date-stripped] counter skipped (non-fatal): {e}")


def _is_reauth_error(exc) -> bool:
    """True iff `exc` is the revoked/expired/missing-token class that means the
    user must reconnect Google (raised by token_manager.get_credentials). Every
    such raise carries 'Please re-authenticate.'; we also match the underlying
    invalid_grant / no-tokens phrasings defensively. Never raises."""
    try:
        msg = str(exc or '').lower()
        return ('re-authenticate' in msg
                or 'no oauth tokens' in msg
                or 'invalid_grant' in msg
                or 'expired or revoked' in msg
                # A token row with an access_token and NO refresh_token can
                # never self-heal (google-auth: "The credentials do not
                # contain the necessary fields need to refresh the access
                # token"). alixanfang, 2026-09-02: every hourly retry raised
                # this, was treated as a transient failure, and alarmed.
                or 'necessary fields need to refresh' in msg)
    except Exception:
        return False


def _is_resend_duplicate_blocked(exc) -> bool:
    """True iff exc is a Resend 409 blocked-duplicate (first send went through).

    Matches email_service.ResendDuplicateBlockedError directly, and falls back
    to string-matching so this works even if the import fails. Never raises.
    """
    try:
        from email_service import ResendDuplicateBlockedError
        if isinstance(exc, ResendDuplicateBlockedError):
            return True
    except Exception:
        pass
    return 'invalid_idempotent_request' in str(exc or '').lower()


def _resend_409_fyi_enabled() -> bool:
    """When ON, Resend 409 duplicate-blocks are reclassified as FYI: job marked
    'duplicate_blocked', no scary alert. Recommended by 2026-07-10 postmortem
    item (d). DEFAULT OFF. Read at call time — flip in Render env vars."""
    v = (os.environ.get('RESEND_409_FYI_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _handle_reauth_pause(db, user_id, user, job_id, exc):
    """Pause a user whose Google tokens are dead: stamp reauth_required_at, mark
    the job 'skipped_reauth' (NOT failed, so the retry/alert loop stops), alert
    the founder ONCE (first detection only), and send the branded reconnect
    email (flag-gated, once per episode). Returns None (the digest is skipped,
    not failed). Fully fail-open."""
    email = (user.get('email') if user else None) or user_id
    newly = False
    try:
        if getattr(exc, 'requires_missing_tokens', False):
            newly = db.mark_reauth_required_if_no_tokens(user_id)
        else:
            newly = db.mark_reauth_required(user_id)
    except Exception as _me:
        print(f"[reauth-pause] mark_reauth_required failed (non-fatal): {_me}")
    if getattr(exc, 'requires_missing_tokens', False) and not newly:
        try:
            still_paused = db.is_reauth_required(user_id)
        except Exception:
            still_paused = False
        if not still_paused:
            try:
                db.complete_digest_job(
                    job_id, status='failed',
                    error='OAuth credentials changed during re-auth handling; retry')
            except Exception as _je:
                print(f"[reauth-pause] race job mark failed (non-fatal): {_je}")
            return None
    try:
        db.complete_digest_job(job_id, status='skipped_reauth',
                               error=f'paused for re-auth: {exc}')
    except Exception as _je:
        print(f"[reauth-pause] job mark failed (non-fatal): {_je}")
    if newly:
        try:
            from web_server import _send_admin_alert
            _send_admin_alert(
                f"Customer must reconnect Gmail: {email}",
                f"What happened: DailyNest can no longer read {email}'s Gmail.\n\n"
                f"What DailyNest did: Paused briefings and stopped automatic "
                f"retries. The approved reconnect sequence will contact the "
                f"customer when enabled.\n\n"
                f"What you need to do: Nothing right now. If the customer does "
                f"not reconnect, follow up from the admin page.\n\n"
                f"Customer ID: {user_id}")
        except Exception as _ae:
            print(f"[reauth-pause] founder alert failed (non-fatal): {_ae}")
    try:
        _maybe_send_reauth_email(db, user_id)
    except Exception as _ee:
        print(f"[reauth-pause] reconnect email failed (non-fatal): {_ee}")
    print(f"[reauth-pause] {email} paused for re-auth (job {job_id}, "
          f"first_detection={newly})")
    return None


def _maybe_send_reauth_email(db, user_id):
    """Send the reconnect email at most once per episode, only when
    REAUTH_RESCUE_ENABLED is on and the user is currently paused with no email
    yet sent. Fail-open.

    When CRM_MONEY_PROTECTION_ENABLED is on, this is Email 7 of the approved
    3-email sequence (immediate on disconnect) and does not require
    REAUTH_RESCUE_ENABLED.
    """
    try:
        from lifecycle import money_protection_enabled, send_reconnect_for_user
        if money_protection_enabled():
            user = db.get_user(user_id)
            if user:
                send_reconnect_for_user(db, user)
            return
    except Exception as _le:
        print(f"[reauth-pause] money-protection reconnect failed "
              f"(non-fatal): {_le}")
    try:
        from email_service import (reauth_rescue_enabled, reauth_rescue_allows,
                                   send_reauth_reconnect_email)
    except Exception as _ie:
        print(f"[reauth-pause] email module import failed (non-fatal): {_ie}")
        return
    if not reauth_rescue_enabled():
        return
    user = db.get_user(user_id)
    if not user or not user.get('email'):
        return
    if not user.get('reauth_required_at') or user.get('reauth_email_sent_at'):
        return
    # REAUTH_RESCUE_ACCOUNTS (2026-09-01): named accounts only when set.
    if not reauth_rescue_allows(user.get('email')):
        print(f"[reauth-pause] {user.get('email')} not in "
              f"REAUTH_RESCUE_ACCOUNTS; reconnect email skipped")
        return
    send_reauth_reconnect_email(user['email'], user.get('display_name') or '')
    try:
        db.mark_reauth_email_sent(user_id)
    except Exception as _me:
        print(f"[reauth-pause] mark_reauth_email_sent failed (non-fatal): {_me}")


def _first_send_gate_sentinel(db, user_id):
    """FIRST_DIGEST_SENTINEL when this send is the user's actual FIRST digest,
    else None. The predicate for the first-digest checks — the deterministic
    coverage gate (FIRST_DIGEST_COVERAGE_GATE_ENABLED) and the AI quality
    review (FIRST_DIGEST_AI_REVIEW_ENABLED, 2026-08-04), two independent
    flags that share this one scope. Both default OFF — returns None the
    moment BOTH flags are off, so dark flags add zero DB work to a regular
    send.

    Rescoped 2026-08-04 (first-touch redesign): "first digest" is now the
    TRUE predicate — no prior digest_history row for this user (one indexed
    EXISTS query, idx_digest_history_user) — instead of the old digest_jobs
    trigger-source proxy, which would silently never fire once the first
    real send arrives as scheduled/catch_up under
    FIRST_DIGEST_ON_SCHEDULE_ENABLED. One definition covers both worlds.
    Known accepted wrinkle: a quiet start writes no digest_history, so the
    digest after a quiet start gets one extra coverage check — safe
    direction (an extra check, never a lost one).

    Raises to the caller on a DB error; the one call site catches and fails
    open (sentinel unset = a regular send, same as every other caller)."""
    import digest_safety_gate as _dsg_first
    if not (_dsg_first.first_digest_coverage_gate_enabled()
            or _dsg_first.first_digest_ai_review_enabled()):
        return None
    # 2026-09-09: was a raw SELECT against a raw SQLite handle (SQLite-only
    # placeholders); now database.py's has_digest_history.
    _fd_seen = db.has_digest_history(user_id)
    return None if _fd_seen else _dsg_first.FIRST_DIGEST_SENTINEL


def run_digest_for_user(user_id: str, recipient_emails: list = None,
                         job_id: str = None, force_saturday_recap: bool = False,
                         render_variant: str = 'prod',
                         subject_override: str = None,
                         force_unknown_pillless: bool = False,
                         force_todo_surface: bool = False,
                         force_enrollment_pill: bool = False,
                         force_layout_refresh: bool = False,
                         _inbox_health_failures: list = None,
                         _oneshot_source_loader=None,
                         allow_repeat: bool = False,
                         _job_trigger_source: str = None):
    """
    Run the digest workflow for a specific multi-user platform user.
    Uses their OAuth credentials and recipients from the database.

    If job_id is provided, updates the digest_jobs table with success/failure status.

    force_saturday_recap (admin preview only): bypass the "today is
    Saturday in user TZ" check on the digest sender AND scan 7 days
    of inbox history (instead of the usual 24h) so the magazine has
    a real week of class_life narratives to draw on. Use only from
    admin preview endpoints — the regular cron path leaves this False.

    _oneshot_source_loader (paired-household path only): gathers every
    member mailbox directly for 2.0 without passing through SmartScanner.

    force_unknown_pillless (admin preview only): force CHANGE 2b
    (UNKNOWN_PILLLESS_ENFORCED) ON for this single render, so the founder
    can preview the finished blank-attribution rule without flipping the
    prod env var. Still a no-op unless BLANK_ATTRIBUTION is on. Default
    False = deployed behavior.

    force_enrollment_pill (admin preview only): force ENROLLMENT_PILL_ENABLED ON
    for this single render, so a real user's before/after can be read off the
    rendered bytes without flipping the prod env var. Default False = deployed
    behavior.

    force_layout_refresh (admin preview only): force DIGEST_LAYOUT_REFRESH ON for
    this single render. No-op unless the render variant is 'new'. Default
    False = deployed behavior.

    force_todo_surface (admin preview only): force the TODO_SURFACE gate ON
    for this single run — BOTH the durable open-actions re-load here and the
    'Ongoing' undated render section in digest_sender — so the founder can
    preview a user's real to-do list without the fleet env flip. Default
    False = deployed behavior.

    allow_repeat: /admin/send-digest?repeat=1 — a deliberate second
    copy after today's letter already went. Default False.
    """
    config = load_config()
    db = Database()

    # If no job_id provided, create one so errors are always tracked
    if not job_id:
        job_id = db.create_digest_job(user_id, trigger_source='direct')
        _job_trigger_source = 'direct'

    import job_liveness
    job_liveness.mark_running(job_id, user_id)

    try:
        user = db.get_user(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")

        # V11 (2026-05-29 audit): the parent's IANA timezone drives a
        # tz-aware "today" so a west-of-UTC evening digest doesn't drop
        # same-day events (Render's clock is UTC). Default to Eastern — the
        # scheduler's own default (scheduler.py) — rather than server UTC.
        user_tz = (user.get('timezone') or 'America/New_York')

        # Durable ownership for scheduled and advance builds. The checkpoint
        # service is default-off; when enabled, retries for the same family and
        # timezone-derived slot share one build and one renewable lease.
        _checkpoint_context = None
        if (render_variant or 'prod') == 'prod':
            from briefing_checkpoint_lifecycle import (
                begin_digest_checkpoint, context_for_claim)
            _checkpoint_claim = begin_digest_checkpoint(
                db, user, job_id, _job_trigger_source or 'direct')
            if _checkpoint_claim.busy or _checkpoint_claim.reason == 'terminal':
                db.complete_digest_job(
                    job_id, status='skipped',
                    error='skipped: briefing build already owned')
                return None
            _checkpoint_context = context_for_claim(db, _checkpoint_claim)

        # Account-holder email. Bound UNCONDITIONALLY here: it's read later by the
        # consolidation gate, the pre-send instrumentation, and logging — all of
        # which run regardless of how recipients were resolved. Previously it was
        # only assigned inside the `if not recipient_emails` branch, so any caller
        # that PASSED recipient_emails (paired-household path, admin ?self/?to sends)
        # left it unbound and tripped UnboundLocalError at the consolidation gate,
        # failing the whole digest. (Regression introduced with event-consolidation.)
        user_email = user.get('email')

        # FULL-PAUSE SWITCH (DIGESTS_PAUSED, founder directive 2026-06-12:
        # "pause all the emails until we are 100% sure of the quality").
        # Read at call time, so a Render env-var flip takes effect on the
        # next run. Skips scanning AND sending for every non-test-bed
        # account BEFORE any Gmail/Anthropic work; founder/test-bed accounts
        # keep running so quality verification keeps flowing. Digests only —
        # drips and transactional email are untouched.
        import digest_safety_gate as _dn_gate
        if _dn_gate.digests_paused() and not _dn_gate.is_exempt(user_email):
            print(f"[digests-paused] skipping digest for "
                  f"{user_email or user_id} (job {job_id}) — "
                  f"DIGESTS_PAUSED is on")
            try:
                db.complete_digest_job(job_id, status='paused',
                                       error='skipped: DIGESTS_PAUSED')
            except Exception as _pause_err:
                print(f"[digests-paused] job mark failed (non-fatal): "
                      f"{_pause_err}")
            _dn_gate.record_pause_skip(db, user_id, user_email)
            # Their customer digest is skipped. Still spawn a founder-only
            # 2.0 copy if they're on the shadow allowlist — otherwise a
            # fleet pause silently eats tomorrow's shadows. persist=False.
            try:
                import oneshot_digest as _oshadow
                _oshadow.maybe_spawn_shadow(user_id, user_email)
            except Exception as _oshadow_err:
                print(f"[oneshot-shadow] pause-skip spawn skipped "
                      f"(non-fatal): {_oshadow_err}")
            return None

        # FIRST-LETTER FREEZE SKIP (FIRST_LETTER_FREEZE, 2026-08-30;
        # skip moved onto this path 2026-08-31). Watchdog retry, Send
        # Now, recovery, and the 2.0 live branch all land here and used
        # to rebuild over a parked first letter (Felicia / Rachel,
        # Sunday 2026-08-30). Admin previews (render_variant != prod)
        # still rebuild so she can look; freeze_build is exempt inside
        # skip_for_open_freeze. Fail-open: any error builds as today.
        if (render_variant or 'prod') == 'prod':
            try:
                import first_letter_freeze as _flf_skip
                if _flf_skip.abandon_rebuild(
                        db, user_id, job_id,
                        where=user_email or user_id, user=user):
                    return None
            except Exception as _flf_skip_err:
                print(f"[freeze] skip check failed open (building): "
                      f"{_flf_skip_err}")
            # OVERNIGHT, MORNING-SLOT FAMILY (2026-09-02): a 7am family's
            # letter retried at 22:00 must not be built now and parked
            # for 06:01 — that mails a stale letter and then blocks the
            # fresh 07:00 one as a duplicate. Skip; their slot is hours
            # away and builds fresh. Fail-open = build as today.
            try:
                import overnight_hold as _onh_skip
                if _onh_skip.abandon_for_morning_slot(
                        db, user, job_id,
                        trigger_source=_job_trigger_source):
                    return None
            except Exception as _onh_skip_err:  # noqa: BLE001
                print(f"[overnight-hold] morning-slot skip failed open "
                      f"(building): {_onh_skip_err}")

        # NEVER-CONNECTED GUARD (2026-07-31, email-first signup). An account
        # can now exist before Gmail is attached. household_is_onboarded keeps
        # those accounts off the scheduler, but an admin "Send Digest Now"
        # still reaches this function directly, and without this the run falls
        # through to get_user_credentials, raises "No OAuth tokens found",
        # matches _is_reauth_error, and fires a founder alert plus a
        # "reconnect your Gmail" email to someone who never connected one.
        #
        # Placed BEFORE anything that can raise into that path. Prior digest
        # history is an override for the same reason it is in
        # household_is_onboarded: a real customer whose tokens were deleted is
        # a re-auth case and must keep reaching the rescue, not be reclassified
        # as never-connected. Fail-open: an error here falls through to the
        # normal path rather than skipping a digest.
        try:
            has_tokens = db.get_user_tokens(user_id) is not None
            has_history = bool(db.get_user_digest_history(user_id, limit=1))
            if not has_tokens and not has_history:
                print(f"[never-connected] skipping digest for "
                      f"{user_email or user_id} (job {job_id}) — no Gmail "
                      f"has ever been connected to this account")
                db.complete_digest_job(
                    job_id, status='skipped_never_connected',
                    error='skipped: no Gmail connected to this account')
                return None
        except Exception as _nc_err:
            print(f"[never-connected] check failed (non-fatal), "
                  f"continuing: {_nc_err}")

        # Defensive pre-binding (2026-06-12): gmail_client and emails are
        # read far below by the radar-preview hook (and gmail_client by
        # DigestSender). Both scan-stage branches assign them today, but a
        # future branch that skips the scan must never turn the hook into an
        # UnboundLocalError — bind safe defaults up front so they are ALWAYS
        # defined. (Same regression class as the user_email binding above.)
        gmail_client = None
        emails = []

        # Build recipient list
        if not recipient_emails:
            recipients = db.get_user_recipients(user_id)
            recipient_emails = [r['email'] for r in recipients]
            if user_email and user_email not in recipient_emails:
                recipient_emails.insert(0, user_email)

        if not recipient_emails:
            raise ValueError("No recipients configured")

        # Digest 2.0 is the only customer letter engine. Every scheduled,
        # manual, recovery, solo, and paired-household send enters here. A
        # failure stops the send; it must never fall through to the retired
        # parser/scanner pipeline.
        return _run_oneshot_live_digest(
            db, user, user_id, user_email, job_id,
            recipient_emails, config,
            allow_repeat=allow_repeat,
            job_trigger_source=_job_trigger_source,
            source_loader=_oneshot_source_loader,
            checkpoint_context=_checkpoint_context,
            inbox_health_failures=_inbox_health_failures)

    except Exception as e:
        # RE-AUTH RESCUE: a revoked/expired/missing-token error is NOT a failure
        # to retry + alert on every run — it's a PAUSE. Stamp the user, mark the
        # job 'skipped_reauth', alert the founder once, queue the reconnect
        # email, and return cleanly so the scheduler/catch-up stop hammering.
        if _is_reauth_error(e):
            try:
                return _handle_reauth_pause(
                    db, user_id, (user if 'user' in locals() else None), job_id, e)
            except Exception as _rp_err:
                print(f"[reauth-pause] handler failed (non-fatal), "
                      f"falling through to normal failure path: {_rp_err}")

        # DUPLICATE-BLOCK RESCUE (2026-07-10 postmortem item d): a Resend 409
        # invalid_idempotent_request means the first send went through — the retry
        # was correctly blocked. Mark it as such and do NOT send a scary alert.
        if _is_resend_duplicate_blocked(e) and _resend_409_fyi_enabled():
            try:
                db.complete_digest_job(
                    job_id, status='duplicate_blocked',
                    error=f"{type(e).__name__}: {e}"[:500])
                print(f"[Digest] duplicate-blocked (FYI) for user {user_id}: "
                      "Resend blocked a retry — first send went through")
            except Exception:
                pass
            return

        import traceback
        error_msg = f"{type(e).__name__}: {e}"
        full_tb = traceback.format_exc()
        print(f"[Digest] FAILED for user {user_id}: {error_msg}")
        print(full_tb)
        db.complete_digest_job(job_id, status='failed', error=error_msg)

        # Alert admin about the failure
        try:
            user_email = user.get('email', user_id) if user else user_id
            from web_server import _send_admin_alert
            _send_admin_alert(
                f"Digest failed for {user_email}",
                f"User: {user_email}\nJob ID: {job_id}\n\n{full_tb}"
            )
        except Exception:
            pass  # Don't let alert failure mask the original error

        raise

    finally:
        job_liveness.mark_done(job_id)


def run_digest_for_household(household_id: str, recipient_emails: list = None,
                             job_id: str = None, force_saturday_recap: bool = False,
                             _job_trigger_source: str = None):
    """Run the digest workflow for a whole household: ONE digest, pulling from
    every active member's inbox, deduplicated, sent to every household
    recipient (members + co-parents/sitters from digest_recipients).

    Digest 2.0 reads each mailbox directly, deduplicates exact cross-inbox
    copies, and writes one household letter. No SmartScanner or ClaudeParser
    stage runs before the writer.

    Caller may pass recipient_emails to override the auto-built list
    (used for admin previews and the like). When None (the default),
    the recipient list comes from fetch_household_recipients.
    """
    db = Database()

    members = db.fetch_active_users_for_household(household_id)
    if not members:
        print(f"[Digest] Household {household_id} has no active members; skipping run")
        return

    # DIGESTS STOPPED BY ACCOUNT HOLDER (holder unsubscribe ladder,
    # 2026-07-30). The holder's "stop my daily digests" writes
    # users.digests_stopped_at on the household state owner — NOT is_active,
    # which means "account deactivated" and would lock them out of the
    # one-click undo (the remember-cookie restore refuses deactivated
    # accounts). This is the send path's replacement for the skip that
    # is_active=0 used to produce via the active-member check above.
    # Checked BEFORE the solo shortcut so it covers both paths, and the skip
    # is recorded on the digest_jobs row so it is never silent.
    # digests_stopped fails open to False: an error here SENDS.
    try:
        _stop_owner_uid = ((db.fetch_household(household_id) or {})
                           .get('primary_user_id')) or members[0]['id']
    except Exception:
        _stop_owner_uid = members[0]['id']
    if db.digests_stopped(_stop_owner_uid):
        if not job_id:
            job_id = db.create_digest_job(_stop_owner_uid,
                                          trigger_source='direct')
            _job_trigger_source = 'direct'
        print(f"[digests-stopped] skipping household digest for household "
              f"{household_id} (job {job_id}) — account holder stopped digests")
        try:
            db.complete_digest_job(
                job_id, status='paused',
                error='skipped: digests stopped by account holder')
        except Exception as _stop_err:
            print(f"[digests-stopped] job mark failed (non-fatal): {_stop_err}")
        return None

    # FIRST-LETTER FREEZE SKIP (FIRST_LETTER_FREEZE, default OFF,
    # 2026-08-30). When a frozen first letter is already parked for this
    # household's primary, the scheduled/catch-up run must NOT rebuild —
    # the 1-minute releaser sends the reviewed snapshot at their slot.
    # Same helper as run_digest_for_user (watchdog / 2.0 live path).
    # Fail-open: any error builds as today.
    try:
        import first_letter_freeze as _flf_skip
        _skip_user = None
        try:
            _skip_user = db.get_user(_stop_owner_uid)
        except Exception:
            _skip_user = None
        if _flf_skip.abandon_rebuild(
                db, _stop_owner_uid, job_id,
                where=f'household {household_id}', user=_skip_user):
            return None
    except Exception as _flf_skip_err:
        print(f"[freeze] skip check failed open (building): {_flf_skip_err}")

    # A solo household uses the same 2.0 entry point without a custom source
    # loader. The engine gathers that member's inbox directly.
    if len(members) == 1:
        primary_user_id = members[0]['id']
        return run_digest_for_user(
            primary_user_id,
            recipient_emails=recipient_emails,
            job_id=job_id,
            force_saturday_recap=force_saturday_recap,
            _job_trigger_source=_job_trigger_source,
        )

    # FULL-PAUSE SWITCH (DIGESTS_PAUSED): the paired path scans EVERY member
    # inbox before delegating, so the pause must short-circuit here — ahead
    # of the scans — not just inside run_digest_for_user. Households with a
    # test-bed member keep running (the per-user gate still owns the send
    # decision).
    import digest_safety_gate as _dn_gate
    if (_dn_gate.digests_paused()
            and not any(_dn_gate.is_exempt(m.get('email')) for m in members)):
        skip_user_id = members[0]['id']
        if not job_id:
            job_id = db.create_digest_job(skip_user_id, trigger_source='direct')
            _job_trigger_source = 'direct'
        print(f"[digests-paused] skipping household digest for "
              f"household {household_id} (job {job_id}) — DIGESTS_PAUSED is on")
        try:
            db.complete_digest_job(job_id, status='paused',
                                   error='skipped: DIGESTS_PAUSED')
        except Exception as _pause_err:
            print(f"[digests-paused] job mark failed (non-fatal): {_pause_err}")
        _dn_gate.record_pause_skip(db, skip_user_id, members[0].get('email'))
        try:
            import oneshot_digest as _oshadow
            for _m in members:
                _oshadow.maybe_spawn_shadow(_m.get('id'), _m.get('email'))
        except Exception as _oshadow_err:
            print(f"[oneshot-shadow] household pause-skip spawn skipped "
                  f"(non-fatal): {_oshadow_err}")
        return None

    primary_user_id = members[0]['id']
    primary_user = db.get_user(primary_user_id)
    _health_failures = []
    _source_loader = _household_oneshot_source_loader(
        db, primary_user,
        days=7 if force_saturday_recap else 2,
        health_failures=_health_failures)

    # Resolve recipient list from the household roster (members +
    # digest_recipients) unless the caller forced a list.
    _scheduled_recipients = not recipient_emails
    if not recipient_emails:
        roster = db.fetch_household_recipients(household_id) or []
        recipient_emails = [r['email'] for r in roster if r.get('email')]
        # Ensure the primary's email is first (matches the legacy per-user
        # behavior where the account holder's address leads the list — the
        # digest_sender uses position 0 for the digest_history attribution).
        primary_email = (primary_user.get('email') if primary_user else None)
        if primary_email and primary_email in recipient_emails:
            recipient_emails.remove(primary_email)
            recipient_emails.insert(0, primary_email)
        elif primary_email:
            recipient_emails.insert(0, primary_email)

    if not recipient_emails:
        raise ValueError(
            f"No recipients configured for household {household_id}"
        )

    # PREVIEW MODE (founder-ordered 2026-07-25). A previewing family's digest
    # is built EXACTLY as normal — same scan, same parse, same render — but
    # delivered to the review address instead of to them, so we find errors in
    # their real mail before their first impression. Founding-member waitlist
    # signups sit here until their wave opens. Applies to a caller-forced
    # recipient list too (an admin preview send is already explicit about its
    # destination, so only the SCHEDULED path can be redirected here — a
    # caller-forced list means someone chose the destination on purpose).
    if _scheduled_recipients and db.is_previewing(primary_user_id):
        _review_to = (os.environ.get('PREVIEW_REVIEW_EMAIL')
                      or os.environ.get('NOTIFY_EMAIL')
                      or 'alixgrosbard@gmail.com')
        print(f"[preview-mode] household {household_id}: digest for "
              f"{recipient_emails[0]} redirected to {_review_to} "
              f"(customer receives nothing)")
        recipient_emails = [_review_to]

    return run_digest_for_user(
        primary_user_id,
        recipient_emails=recipient_emails,
        job_id=job_id,
        force_saturday_recap=force_saturday_recap,
        _inbox_health_failures=_health_failures,
        _oneshot_source_loader=_source_loader,
        _job_trigger_source=_job_trigger_source,
    )


def reparse_emails_for_user(user_id: str, gmail_ids, pace_seconds: float = 2.0) -> dict:
    """Targeted re-parse of SPECIFIC emails (by gmail_id) to correct stored data with
    the fixed parser — WITHOUT the whole-window re-fetch that 502s the single gunicorn
    worker. Per email: hard-delete its un-protected outputs (so add_pending_event's
    drift-dedup can't keep the OLD wrong date), fetch JUST that one message, re-parse
    it, re-persist. Tiny per-message bursts + a sleep between keep the lone worker
    responsive. Returns counts. Reusable for any "re-process these emails" need."""
    import time as _time
    import uuid as _uuid
    from auth import get_user_credentials
    from googleapiclient.discovery import build as _build
    import google_auth_httplib2 as _ga, httplib2 as _h2

    config = load_config()
    db = Database()
    counts = {'emails': 0, 'events_deleted': 0, 'actions_deleted': 0,
              'events_persisted': 0, 'actions_persisted': 0, 'errors': 0,
              'events_skipped_past': 0, 'events_parsed': 0, 'actions_parsed': 0,
              'skipped_gids': [], 'error_details': [], 'error': None}
    user = db.get_user(user_id)
    if not user:
        counts['error'] = 'user not found'
        return counts
    user_tz = user.get('timezone') or 'America/New_York'
    creds = get_user_credentials(user_id)
    if not creds:
        counts['error'] = 'no OAuth credentials'
        return counts

    gmail_client = GmailClient.__new__(GmailClient)
    gmail_client.credentials_dir = None
    gmail_client.creds = creds
    http = _ga.AuthorizedHttp(creds, http=_h2.Http(timeout=60))
    gmail_client.service = _build('gmail', 'v1', http=http)

    user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
    prefs = db.get_user_priorities(user_id)
    known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
    parser = ClaudeParser(
        model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
        user_name=user_name, priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'), skip_topics=prefs.get('skip_topics'),
        known_children=known_children, user_id=user_id, db=db, timezone=user_tz)
    today_str = today_iso(user_tz)

    for gid in (gmail_ids or []):
        if not gid:
            continue
        try:
            # Fetch FIRST — only delete the old (wrong) rows once we actually hold
            # the replacement email. A failed fetch then leaves the existing row
            # untouched and re-runnable instead of losing the item entirely.
            email = gmail_client._get_email_details(gid)
            # NEWSLETTER LINK-FOLLOW on the REPARSE path (2026-07-13): the
            # organic scan applies this in smart_scanner, but reparse re-fetches
            # raw — without this, a deep-rescan of an enrolled camp's link-shell
            # weekly parses zero events (blair's Ramapo Week 3 rescan). Same
            # gate, same fail-open: original body on any error.
            if email:
                try:
                    import link_fetcher as _lf_rp
                    if _lf_rp._newsletter_link_follow_enabled():
                        _rp_domains = set()
                        try:
                            if hasattr(db, 'get_detected_camp_domains'):
                                _rp_domains = db.get_detected_camp_domains(
                                    user_id) or set()
                        except Exception:
                            pass
                        _nl_outcomes = []
                        email['body'] = _lf_rp.augment_body_with_newsletter_link(
                            email.get('body') or '',
                            email.get('sender') or '',
                            email.get('subject') or '',
                            raw_html=email.get('raw_html') or '',
                            children=known_children,
                            detected_camp_domains=_rp_domains,
                            outcomes_sink=_nl_outcomes,
                        )
                        if _nl_outcomes:
                            counts.setdefault('newsletter_follow', []).extend(
                                f"{gid[:8]}:{r}:{c}" for r, c in _nl_outcomes)
                except Exception as _nl_rp_e:
                    print(f"[reparse] newsletter link-follow skipped "
                          f"(non-fatal): {_nl_rp_e}")
            if not email:
                # Deleted message / transient Gmail error. Old rows are still
                # intact (we hadn't deleted yet) — surface it so the operator
                # can re-run, rather than silently leaving it half-done.
                counts['skipped_gids'].append(gid)
                print(f"[reparse] gid={gid} fetch returned no email — skipped (old rows left intact)")
                continue
            ev_d, ac_d = db.delete_reparse_targets(user_id, gid)
            counts['events_deleted'] += ev_d
            counts['actions_deleted'] += ac_d
            counts['emails'] += 1
            parsed = parser.parse_emails([email])
            counts['events_parsed'] += len(parsed.get('events', []))
            counts['actions_parsed'] += len(parsed.get('action_items', []))
            for event in parsed.get('events', []):
                try:
                    ed = (event.get('date') or '').strip()
                    if not ed or ed[:10] < today_str:
                        counts['events_skipped_past'] += 1
                        continue
                    mt = (event.get('memory_type') or 'durable').strip().lower()
                    if mt not in ('durable', 'milestone', 'transactional'):
                        mt = 'durable'
                    db.add_pending_event(
                        event_id=str(_uuid.uuid4()),
                        title=(event.get('title') or 'Event').strip(),
                        start_time=ed, end_time=event.get('end_date'),
                        description=event.get('description') or '',
                        all_day=event.get('all_day', True), child_name=event.get('child'),
                        source_email_id=event.get('gmail_id') or gid,
                        source_subject=event.get('source_subject_full') or event.get('source_subject') or '',
                        source_sender=event.get('source_sender') or '', user_id=user_id,
                        memory_type=mt,
                        activity_type=_normalize_activity_type(event.get('activity_type')),
                        priority=bool(event.get('priority')),
                        thread_id=event.get('thread_id') or '',
                        event_group_id=event.get('event_group_id'),
                        door_kid_source=_door_kid_source_of(event))
                    counts['events_persisted'] += 1
                except Exception as _pe:
                    counts['errors'] += 1
                    if len(counts['error_details']) < 10:
                        counts['error_details'].append(
                            f"event gid={gid} {type(_pe).__name__}: {_pe}"[:200])
                    print(f"[reparse persist-fail event] gid={gid} "
                          f"title={(event.get('title') or '')!r} exc={type(_pe).__name__}: {_pe}")
            for item in parsed.get('action_items', []):
                try:
                    task = (item.get('task') or '').strip()
                    if not task:
                        continue
                    db.add_action_item(
                        item_id=str(_uuid.uuid4()), task=task, user_id=user_id,
                        deadline=item.get('deadline'), urgency=item.get('urgency', 'low'),
                        child_name=item.get('child'),
                        source_email_id=item.get('gmail_id') or gid,
                        source_subject=item.get('source_subject_full') or '', item_type='action',
                        activity_type=_normalize_activity_type(item.get('activity_type')),
                        priority=bool(item.get('priority')),
                        thread_id=item.get('thread_id') or '',
                        event_group_id=item.get('event_group_id'),
                        parent_actionable=item.get('parent_actionable'),
                        door_kid_source=_door_kid_source_of(item))
                    counts['actions_persisted'] += 1
                except Exception as _pa:
                    counts['errors'] += 1
                    if len(counts['error_details']) < 10:
                        counts['error_details'].append(
                            f"action gid={gid} {type(_pa).__name__}: {_pa}"[:200])
                    print(f"[reparse persist-fail action] gid={gid} "
                          f"task={(item.get('task') or '')!r} exc={type(_pa).__name__}: {_pa}")
            _time.sleep(max(0.0, pace_seconds))   # pace: keep the single worker responsive
        except Exception as e:
            counts['errors'] += 1
            if len(counts['error_details']) < 10:
                counts['error_details'].append(
                    f"gid={gid} {type(e).__name__}: {e}"[:200])
            print(f"[reparse] gid={gid} failed: {type(e).__name__}: {e}")
    return counts


def run_initial_scan_for_user(user_id: str, hours_back: int = None, job_id: str = None) -> dict:
    """
    One-time deep scan that backfills pending_events from the user's last
    N days of email. Default is the most recent May 1 with a 120-day floor
    (founder 2026-08-14) — a fixed 30-day window misses fall registrations
    that landed in May.

    Used:
      1. At signup completion, so a new customer's first digest already
         has a populated Coming Up section instead of being empty for the
         first 24 hours of their account.
      2. As an admin-triggered backfill for existing customers when
         events appear to be missing (e.g. an email arrived before they
         connected, or a row got deleted by cleanup).

    Does NOT send a digest email. Just runs the smart scanner + parser
    over the longer window, then persists every dated event to
    pending_events. Action items, schedule changes, items_to_bring are
    written too via add_action_item so they show up in the next digest.

    Returns a dict with counts so callers can report back.
    """
    if hours_back is None:
        import oneshot_digest as _look
        hours_back = _look.lookback_hours_to_may1()
    from auth import get_user_credentials

    config = load_config()
    db = Database()

    if not job_id:
        job_id = db.create_digest_job(user_id, trigger_source='initial_scan')

    import job_liveness
    job_liveness.mark_running(job_id, user_id)

    counts = {'emails_scanned': 0, 'events_persisted': 0,
              'action_items_persisted': 0, 'days_back': hours_back // 24}

    try:
        user = db.get_user(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")
        user_tz = (user.get('timezone') or 'America/New_York')  # V11: parent-local "today"

        creds = get_user_credentials(user_id)
        if not creds:
            raise ValueError(f"Could not load OAuth credentials for user {user_id}")

        # Build a Gmail client with OAuth creds (no file-based auth)
        from googleapiclient.discovery import build
        gmail_client = GmailClient.__new__(GmailClient)
        gmail_client.credentials_dir = None
        gmail_client.creds = creds
        import google_auth_httplib2, httplib2
        http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
        gmail_client.service = build('gmail', 'v1', http=http)

        # Smart scan with the LONGER window
        scanner = SmartScanner(
            gmail_client=gmail_client,
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
            user_id=user_id,
            db=db,
        )
        # prefer_newest: when the 30-day window overruns the scanner's fetch
        # cap, keep the NEWEST slice. The old default (catch-up oldest-first)
        # built an ad signup's FIRST digest from the oldest ~400 of ~600
        # messages — this week's actionable mail was the part dropped, while
        # the signup preview (also newest-first) showed the opposite. Only
        # future-dated events are persisted below anyway, so the month-old
        # tail was mostly discarded after parsing.
        emails = _stamp_scanned_mailbox(
            scanner.scan(hours_back=hours_back, prefer_newest=True), user_id)
        counts['emails_scanned'] = len(emails)
        print(f"[InitialScan] {len(emails)} kid-related emails found in last {hours_back}h for {user.get('email')}")

        if not emails:
            db.complete_digest_job(job_id, status='success')
            return counts

        # Parse with full child context
        user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
        prefs = db.get_user_priorities(user_id)
        known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
        parser = ClaudeParser(
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
            user_name=user_name,
            priorities=prefs.get('priorities'),
            watch_keywords=prefs.get('watch_keywords'),
            skip_topics=prefs.get('skip_topics'),
            known_children=known_children,
            # Wire db + user_id like the digest/week-ahead paths so the
            # post-extraction recovery passes that need them work here too —
            # notably block 0c (camp transportation), whose first-day anchor is
            # read from already-committed pending_events via get_week_ahead_events.
            # Without this, a rescan could only anchor off an in-batch camp-start
            # email, so a camp whose start-date email predates the rescan window
            # would silently drop the bus/pickup reminder.
            user_id=user_id, db=db,
            timezone=user_tz,
        )
        parsed_data = parser.parse_emails(emails)

        persisted = persist_parsed_like_initial_scan(
            db, user_id, parsed_data, user_tz, source_emails=emails)
        counts['events_persisted'] = persisted['events_persisted']
        counts['action_items_persisted'] = persisted['action_items_persisted']

        print(f"[InitialScan] Persisted {counts['events_persisted']} event(s) "
              f"and {counts['action_items_persisted']} action(s) for {user.get('email')}")

        db.complete_digest_job(job_id, status='success')
        return counts

    except Exception as e:
        import traceback
        error_msg = f"{type(e).__name__}: {e}"
        full_tb = traceback.format_exc()
        print(f"[InitialScan] FAILED for user {user_id}: {error_msg}")
        print(full_tb)
        try:
            db.complete_digest_job(job_id, status='failed', error=error_msg)
        except Exception:
            pass
        raise

    finally:
        job_liveness.mark_done(job_id)
