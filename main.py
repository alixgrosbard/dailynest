#!/usr/bin/env python3
"""
DailyNest digest pipeline.

Public entry points:
    run_digest_for_user(user_id, recipient_emails=None, job_id=None)
        Multi-user production path. Called by the scheduler and by
        /admin endpoints in web_server.py.

    run_week_ahead_for_user(user_id, job_id=None, test_mode=False)
        Multi-user Sunday "week ahead" recap. Called by scheduler.py.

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


def _household_oneshot_source_loader(db, user, preloaded_emails):
    """Keep the existing May1 claim owner while gathering each actual inbox."""
    def load(mode, as_of):
        if mode == 'current':
            return list(preloaded_emails)
        if mode != 'may1':
            raise ValueError('Unknown household source window')
        import oneshot_digest
        household_id = user.get('household_id')
        members = db.fetch_active_users_for_household(household_id) if household_id else []
        if not members:
            raise ValueError('No active household source accounts')
        gathered = []
        for member in members:
            # Do not mark the household's first deep scan complete if one
            # required inbox failed. Existing claim cleanup handles retry.
            gathered.extend(_stamp_scanned_mailbox(
                oneshot_digest.gather_may1_emails(member['id'], as_of=as_of), member['id']))
        return _dedup_household_sources(gathered)
    return load


def _collect_household_raw_emails(household_id, db, force_saturday_recap=False):
    """Scan every active member's inbox and return the merged + deduped
    pool of kid-related raw emails for the household.

    Returns a tuple (merged_emails, members, primary_user_id, health_failures)
    where:
      - merged_emails is the deduped pool (list of raw email dicts)
      - members is the list of active member rows (primary first)
      - primary_user_id is the user_id of the primary member (used downstream
        as the "owning user" for kid lookups, learned-pattern writes,
        and digest_history attribution)
      - health_failures is the per-member inbox-health list (Amendment C2):
        one dict {'first_name', 'email', 'last_success_at'} per member whose
        inbox could NOT be scanned this run. Populated only when
        INBOX_HEALTH_DISCLOSURE_ENABLED is on; an empty list otherwise, so the
        flag-OFF path is byte-identical to before.

    Per-member resilience: if one member's OAuth is revoked OR their
    scanner raises, that member is skipped silently and the loop continues
    with the remaining inboxes. The household still gets a digest — just
    without coverage of the failed inbox. For a 1-person household this
    degrades to "no emails this run."

    Preserve each mailbox's message identity. Cross-inbox copies collapse
    only when their available original content and metadata are identical;
    matching subjects or message IDs alone cannot establish a duplicate.
    """
    from auth import get_user_credentials
    from inbox_health import inbox_health_disclosure_enabled, first_name_for

    config = load_config()

    members = db.fetch_active_users_for_household(household_id)
    if not members:
        return [], [], None, []

    primary_user_id = members[0]['id']
    scan_hours = 168 if force_saturday_recap else config.get('scan_hours', 24)
    model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')

    # Amendment C2: record which member inboxes we could not scan so the digest
    # can disclose the coverage gap instead of shipping all-clear. Only built
    # when the flag is on; stays empty otherwise (flag-OFF = prior behavior).
    disclose_health = inbox_health_disclosure_enabled()
    health_failures = []

    def _note_inbox_failure(member_row):
        if not disclose_health:
            return
        try:
            # Cheapest existing "last worked" signal (no new schema): the token
            # row's updated_at is stamped on every successful save/refresh.
            tok = db.get_user_tokens(member_row['id']) or {}
            last_ok = tok.get('updated_at')
        except Exception:
            last_ok = None
        health_failures.append({
            'first_name': first_name_for(
                member_row.get('display_name'), member_row.get('email')),
            'email': member_row.get('email'),
            'last_success_at': last_ok,
        })

    merged_raw_emails = []
    for member in members:
        member_uid = member['id']
        try:
            creds = get_user_credentials(member_uid)
            if not creds:
                print(
                    f"[Digest] Household {household_id} member "
                    f"{member.get('email')} has no/revoked OAuth creds; "
                    f"skipping their inbox"
                )
                _note_inbox_failure(member)
                continue
            gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), member_uid)
            scanner = SmartScanner(
                gmail_client=gmail_client,
                model=model,
                user_id=member_uid,
                db=db,
            )
            member_emails = _stamp_scanned_mailbox(
                scanner.scan(hours_back=scan_hours), member_uid)
            print(
                f"[Digest] Household {household_id}: found "
                f"{len(member_emails)} kid-related emails in "
                f"{member.get('email')}'s inbox"
            )
            merged_raw_emails.extend(member_emails)
        except Exception as e:
            # Don't let one member's scan failure kill the whole household
            # digest. Other inboxes still produce coverage.
            import traceback as _tb
            print(
                f"[Digest] Scan failed for household {household_id} member "
                f"{member.get('email')}: {type(e).__name__}: {e}"
            )
            _tb.print_exc()
            _note_inbox_failure(member)
            continue

    deduped = _dedup_household_sources(merged_raw_emails)
    if len(deduped) != len(merged_raw_emails):
        print(
            f"[Digest] Household {household_id}: dedup collapsed "
            f"{len(merged_raw_emails)} → {len(deduped)} raw emails "
            f"across {len(members)} inboxes"
        )
    return deduped, members, primary_user_id, health_failures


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


def _one_brain_dual_trial_must_fail_closed(user_email):
    """A one-brain trial may fail, but it may never become a 1.0 send.

    Founder-only on purpose (oneshot_digest.one_brain_strict_for), even
    now that the engine runs for every 2.0 family: a brand-new customer
    whose trial errors must still get a 1.0 first letter, not nothing."""
    import oneshot_digest
    return oneshot_digest.one_brain_strict_for(user_email)


def _source_binding_trial_must_fail_closed(error):
    """Citation failures cannot silently turn a 2.0 trial into a 1.0 send."""
    try:
        from oneshot_source_binding import SourceBindingError
        return isinstance(error, SourceBindingError)
    except ImportError:
        return False


def _run_oneshot_live_digest(db, user, user_id, user_email, job_id,
                             recipient_emails, config, graded=None,
                             allow_repeat=False, job_trigger_source=None,
                             preloaded_emails=None, checkpoint_context=None):
    """Digest 2.0 live engine for one allowlisted account. Skips the parser,
    promoters, and B4.x. Fail-closed: AI down → no send, founder alert.
    Pass `graded=` to ship a briefing we already scored (new-user dual
    trial) instead of writing 2.0 a second time on a different inbox slice."""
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
    # background spawn, byte-identical. Graded new-user letters were
    # already built (dual trial uses the same May 1 gather when the
    # flag is on); do not rebuild them on a 2-day slice. Dual-trial
    # persist=False never spends the claim; the live persist of that
    # graded letter does.
    if _use_letter_ledger:
        if graded is not None:
            parsed = {'error': (
                'live letter ledger cannot accept a separately written '
                'graded letter')}
        else:
            parsed = _letter_ledger_live.build_letter(
                db, user_id, user_email,
                day=_advance_context['delivery_day'], base_url=base_url)
    else:
        may1_first = (
            graded is None and oneshot_digest.first_letter_may1_enabled())
        try:
            if not may1_first:
                oneshot_digest.maybe_spawn_cutover_deep_scan(
                    user_id, user_email)
        except Exception as _deep_err:
            print(f"[oneshot] may1 spawn skipped: {_deep_err}")

        # first_double_check is always on: the engine itself decides whether
        # this family still has an unspent opening-letter slot. It used to be
        # `graded is None`, which meant a new family's graded FIRST letter was
        # the only letter the deep read never saw.
        source_kwargs = ({'live_source_loader': _household_oneshot_source_loader(
            db, user, preloaded_emails)} if preloaded_emails is not None else {})
        parsed = oneshot_digest.run_oneshot_digest(
            db, user_id, days=2, persist=True, base_url=base_url,
            caller_prefix='oneshot_digest',
            first_double_check=True,
            parsed=graded,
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
    # placeholders); now database.py/database_pg.py's has_digest_history.
    _fd_seen = db.has_digest_history(user_id)
    return None if _fd_seen else _dsg_first.FIRST_DIGEST_SENTINEL


def run_digest_for_user(user_id: str, recipient_emails: list = None,
                         job_id: str = None, force_saturday_recap: bool = False,
                         _preloaded_emails: list = None, render_variant: str = 'prod',
                         subject_override: str = None,
                         force_unknown_pillless: bool = False,
                         force_todo_surface: bool = False,
                         force_enrollment_pill: bool = False,
                         force_layout_refresh: bool = False,
                         _inbox_health_failures: list = None,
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

    _preloaded_emails (household merge path only): when not None, skip
    the inbox scan stage and use this list as the kid-related email
    corpus directly. Used by run_digest_for_household to feed the
    parse/persist/send pipeline a merged-and-deduped pool of emails
    from multiple inboxes. When None (the default + every per-user
    caller), behavior is identical to the legacy path: scan this
    user's own inbox via SmartScanner. The leading underscore signals
    "internal — solo callers should leave this alone."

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
    from auth import get_user_credentials
    from token_manager import TokenManager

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
        if _preloaded_emails is None:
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

        # DIGEST 2.0 live engine (default OFF). Allowlisted accounts skip the
        # parser / promoter / B4.x tower entirely. Instant rollback = unset
        # ONESHOT_DIGEST_ENABLED. See docs/DIGEST_THAT_WORKS_2026-08-14.md.
        try:
            import oneshot_digest as _oneshot
            if _oneshot.user_on_live_path(user_email, user=user, db=db):
                return _run_oneshot_live_digest(
                    db, user, user_id, user_email, job_id,
                    recipient_emails, config,
                    allow_repeat=allow_repeat,
                    job_trigger_source=_job_trigger_source,
                    preloaded_emails=_preloaded_emails,
                    checkpoint_context=_checkpoint_context)
        except Exception as _oneshot_live_err:
            # Do not fall through into the old pipeline on a live-path
            # exception after the branch was taken — fail closed.
            if 'oneshot_digest' in sys.modules:
                import oneshot_digest as _oneshot_retry
                if _oneshot_retry.user_on_live_path(
                        user_email, user=user, db=db):
                    print(f"[oneshot] LIVE path raised for {user_email}: "
                          f"{_oneshot_live_err}")
                    raise
            print(f"[oneshot] live-gate check skipped (non-fatal): "
                  f"{_oneshot_live_err}")

        # Gmail client + scan stage. SKIPPED when _preloaded_emails was
        # passed in by run_digest_for_household — that path has already
        # scanned across every member inbox and merged the results.
        if _preloaded_emails is not None:
            emails = _preloaded_emails
            # Still need a GmailClient for DigestSender below (it uses
            # gmail_client only as a tagged handle; the actual sending
            # goes through Resend via email_service.send_email). Build it
            # from this user's own creds so the send-path's idempotency
            # accounting + per-recipient personalization continues to
            # work exactly as before.
            creds = get_user_credentials(user_id)
            if not creds:
                raise ValueError(
                    f"Could not load OAuth credentials for primary user {user_id}. "
                    f"Please re-authenticate."
                )
            gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)
            print(
                f"[Digest] Using preloaded merged corpus of {len(emails)} "
                f"emails for primary user {user.get('email')} "
                f"(household merge path)"
            )
        else:
            # Get user's Gmail client with their OAuth credentials
            creds = get_user_credentials(user_id)
            if not creds:
                raise ValueError(f"Could not load OAuth credentials for user {user_id}. Please re-authenticate.")

            gmail_client = _bind_mailbox(_build_gmail_client_from_creds(creds), user_id)

            # Smart scan
            scanner = SmartScanner(
                gmail_client=gmail_client,
                model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
                user_id=user_id,
                db=db,
            )
            # Saturday preview override: scan a full week so the magazine
            # has class_life material from the whole week (newsletters that
            # arrived Mon-Fri) — daily run keeps the standard 24h window.
            scan_hours = 168 if force_saturday_recap else config.get('scan_hours', 24)
            emails = _stamp_scanned_mailbox(
                scanner.scan(hours_back=scan_hours), user_id)
            print(f"Found {len(emails)} kid-related emails for user {user.get('email')}")

        # INBOX-BASED CAMP DETECTION (2026-06-13). Refresh the family's detected
        # camps from their own scanner-seen mail so the scanner force-include
        # tier + recall coverage run off DETECTED camps, not the near-empty
        # children.camp field (the 99% who never registered a camp). Detection
        # reads processed_emails + capture_log, so running it here picks up this
        # scan's captures and feeds the NEXT scan. Gated by CAMP_DETECTION_ENABLED
        # + the scanner allowlist; a no-op (writes nothing) when off. Fail-soft —
        # detection must never break a digest.
        # RAMPED 2026-06-13: fleet-wide behind the env kill switch. No longer
        # runs for any user when _camp_detection_enabled() is true. Writes
        # nothing (clean no-op) when off or when nothing is detected. Fail-soft.
        try:
            from smart_scanner import _camp_detection_enabled as _cde
            if _cde() and user_id:
                import camp_detection as _camp_det
                _n_camps = _camp_det.detect_and_persist_for_user(db, user_id)
                if _n_camps:
                    print(f"[Digest] detected/refreshed {_n_camps} camp(s) for "
                          f"{user.get('email')}")
        except Exception as _cd_e:
            print(f"[Digest] camp detection skipped (non-fatal): {_cd_e}")

        # Registered children + parent's first name are needed by both
        # the parser (when emails arrived) and the Discovery block (which
        # runs even on quiet email days for Path 3). Compute once, up front.
        known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
        # Build the alias set used by all three discovery paths to skip
        # names that already correspond to a registered child. See
        # _build_known_kid_aliases for the alias rules. Parent's first
        # name is folded in so "Hi Alix" mentions don't surface as a
        # child suggestion.
        user_first_name = (user.get('display_name') or '').strip().split()[0:1]
        known_kid_aliases = _build_known_kid_aliases(
            known_children,
            parent_first_name=user_first_name[0] if user_first_name else None,
        )

        # New families: write both briefings on the same first-digest mail.
        # Start them on 2.0 unless the old briefing is clearly better.
        _dual_parsed = None
        try:
            import oneshot_cutover as _cutover
            if _cutover.should_dual_trial_new_user(user, db=db):
                print(f"[Digest] new-user dual trial (1.0 vs 2.0) "
                      f"for {user_email}")
                _dual = _cutover.run_new_user_dual_trial(
                    db, user, emails=emails or [],
                    children=known_children, spawn_scan=False,
                    **({'live_source_loader': _household_oneshot_source_loader(
                        db, user, emails)} if _preloaded_emails is not None else {}))
                if _dual.get('use_oneshot'):
                    print(f"[Digest] dual trial picked 2.0 for {user_email}")
                    return _run_oneshot_live_digest(
                        db, user, user_id, user_email, job_id,
                        recipient_emails, config,
                        graded=_dual.get('oneshot_result'),
                        allow_repeat=allow_repeat,
                        job_trigger_source=_job_trigger_source,
                        checkpoint_context=_checkpoint_context)
                _dual_parsed = _dual.get('pipeline_parsed')
                print(
                    f"[Digest] dual trial kept 1.0 for {user_email}: "
                    f"{((_dual.get('grade') or {}).get('winner') or '')}"
                )
        except Exception as _dual_err:
            if (_source_binding_trial_must_fail_closed(_dual_err)
                    or _one_brain_dual_trial_must_fail_closed(user_email)):
                print(f"[one-brain] dual trial failed closed for "
                      f"{user_email}: {_dual_err}")
                raise
            print(f"[Digest] dual trial skipped (non-fatal): {_dual_err}")

        if not emails:
            # Leave summary empty so the digest renderer's context-aware
            # narrative fallback can pivot to what's still on the radar
            # (coming_up events, action items still due). Avoids implying
            # we only look at the last 24 hours of inbox — DailyNest's job
            # is to surface the thing from two weeks ago that matters
            # tomorrow, even on quiet email mornings.
            parsed_data = {
                'events': [], 'action_items': [], 'schedule_changes': [],
                'items_to_bring': [], 'summary': ''
            }
        else:
            user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
            prefs = db.get_user_priorities(user_id)
            # Pass full child dicts (name + school + class + keywords) so the
            # parser can route school newsletters to the correct kid instead
            # of guessing.
            parser = ClaudeParser(
                model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
                user_name=user_name,
                priorities=prefs.get('priorities'),
                watch_keywords=prefs.get('watch_keywords'),
                skip_topics=prefs.get('skip_topics'),
                known_children=known_children,
                user_id=user_id,
                db=db,
                timezone=user_tz,
                user_email=user_email,
            )
            if _dual_parsed is not None:
                parsed_data = _dual_parsed
            else:
                parsed_data = parser.parse_emails(emails)

            # Hallucination guard: verify each extracted event/action/etc.
            # is grounded in its source email body. Runs for every user.
            # Verifier is fail-open — if the Haiku call errors or answers
            # UNSURE, the item is kept. Adds ~$0.001 of API cost per item;
            # ~$0.01 per typical digest. Worth it for the trust win.
            try:
                parsed_data = parser.verify_extractions(parsed_data, emails)
            except Exception as e:
                print(f"[Digest] Verifier pass error (continuing without): {e}")

            # Date provenance guard: never show a GUESSED date. If a freshly-parsed
            # event's date isn't grounded in its source email (no explicit date, and
            # no nearby relative/weekday reference that could resolve to it), strip
            # the date -> undated, rather than render a fabricated day. Anchor: a
            # Ramapo transportation email (no dates at all) fabricated a June 22 camp
            # row. GATED (allowlist + DATE_PROVENANCE_ENABLED, default OFF). Fail-open.
            try:
                import date_provenance as _dp
                if _dp.provenance_enabled(user_email):
                    _n = _dp.strip_guessed_dates(parsed_data, emails)
                    if _n:
                        print(f"[Digest] date-provenance stripped {_n} guessed "
                              f"date(s) for {user_email}")
            except Exception as e:
                print(f"[Digest] date-provenance skipped (non-fatal): {e}")

            # SHADOW (DATE_RESOLVER_SHADOW + 5-friendly allowlist, default OFF):
            # after the incumbent strip decides, run the C5 resolver on the SAME
            # events and LOG disagreements only. The incumbent decision above is
            # NEVER altered; this block resolves nothing into the pipeline. Fully
            # fail-open (the whole block is wrapped) so it can never break a send.
            try:
                import date_resolver as _dr
                if _dr.shadow_enabled() and \
                        _dp.user_in_date_allowlist(user_email):
                    _by_id = {}
                    for _em in (emails or []):
                        _gid = (_em.get('id') or _em.get('gmail_id')
                                or _em.get('source_email_id'))
                        if _gid:
                            _by_id[_gid] = _em
                    for _ev in (parsed_data.get('events') or []):
                        if not isinstance(_ev, dict):
                            continue
                        _gid = _ev.get('source_email_id') or _ev.get('gmail_id')
                        _em = _by_id.get(_gid) or {}
                        _subject = _em.get('subject') or ''
                        _body = _subject + '\n' + (_em.get('body')
                                                   or _em.get('snippet') or '')
                        _anchor = _dp.email_iso(_em.get('date') or '')
                        # Incumbent verdict for THIS event: strip_guessed_dates
                        # leaves a _date_stripped breadcrumb when it stripped.
                        _inc = 'STRIPPED' if _ev.get('_date_stripped') else 'KEPT'
                        _dr.run_shadow(user_email, [_ev], _body, _anchor,
                                       [_inc], context='digest', tz=user_tz)
            except Exception as e:
                print(f"[date-resolver-shadow] digest skipped (non-fatal): {e}")

            # SHADOW (DATE_SPAN_ADMISSION_SHADOW + same 5-friendly allowlist,
            # default OFF): Amendment B2 relational grounding. The resolver
            # shadow directly above hands date_resolver the WHOLE email body
            # for every item pulled from it, which cannot tell a multi-item
            # email's items apart — a camp newsletter naming five different
            # weekly session dates can resolve one item against a date that
            # actually belongs to a different week and log a false CONFLICT.
            # This block additionally narrows to each item's OWN quoted
            # date_span (populated only when DATE_SPAN_EXTRACTION_ENABLED is
            # also on for this user — see claude_parser._verify_grounding)
            # and logs whether that narrowing changes the verdict. Pure
            # logging, alters nothing, covers both events (dates) and action
            # items (deadlines) since the real incident this responds to
            # (a town newsletter's items minted with invented deadlines) is
            # an action-item case. Fully fail-open.
            try:
                import date_span_admission as _dsa
                if _dsa.shadow_enabled() and \
                        _dp.user_in_date_allowlist(user_email):
                    _by_id2 = {}
                    for _em in (emails or []):
                        _gid = (_em.get('id') or _em.get('gmail_id')
                                or _em.get('source_email_id'))
                        if _gid:
                            _by_id2[_gid] = _em

                    def _shadow_one(_it, _date_field):
                        _gid = _it.get('source_email_id') or _it.get('gmail_id')
                        _em = _by_id2.get(_gid) or {}
                        _subject = _em.get('subject') or ''
                        _body = _subject + '\n' + (_em.get('body')
                                                   or _em.get('snippet') or '')
                        _anchor = _dp.email_iso(_em.get('date') or '')
                        _global = _dr.resolve_and_admit([_it], _body, _anchor,
                                                        tz=user_tz)
                        _dsa.run_shadow(user_email, [_it], _body, _anchor,
                                        _global, context='digest',
                                        tz=user_tz)

                    for _ev in (parsed_data.get('events') or []):
                        if isinstance(_ev, dict):
                            _shadow_one(_ev, 'date')
                    for _act in (parsed_data.get('action_items') or []):
                        if isinstance(_act, dict):
                            _shadow_one(_act, 'deadline')
            except Exception as e:
                print(f"[date-span-admission-shadow] digest skipped "
                      f"(non-fatal): {e}")

            # CLASS 8 (SESSION_START_WEEKEND_ABSTAIN, default OFF): a session /
            # camp-START event dated on a WEEKEND is almost always a mis-bound
            # date; demote it to undated unless the source explicitly places the
            # start on that weekend day. Independent of provenance_enabled (rides
            # its own flag), so it works for all users. Fail-open.
            try:
                import date_provenance as _dpw
                if _dpw._session_weekend_abstain_enabled():
                    _wn = _dpw.demote_implausible_session_dates(parsed_data, emails)
                    if _wn:
                        print(f"[Digest] session-weekend abstain demoted {_wn} "
                              f"implausible weekend session-start date(s) for "
                              f"{user_email}")
            except Exception as e:
                print(f"[Digest] session-weekend abstain skipped (non-fatal): {e}")

            # FAR-FUTURE YEAR GUARD (FAR_FUTURE_YEAR_GUARD, default OFF): an
            # undated recurring reference whose month already passed this year
            # ("Camp Closed - July 5") gets resolved FORWARD to the next
            # occurrence, minting a confident event ~11 months out that never
            # ages out of Coming Up. Measured 2026-08-10: 9 accounts each
            # carrying a phantom 2027-07-05. Demotes to UNDATED (recoverable)
            # unless the source actually names that year. Rides its own flag,
            # all users. Fail-open.
            try:
                import date_provenance as _dpf
                _ffn = _dpf.demote_far_future_unyeared_dates(parsed_data, emails)
                if _ffn:
                    print(f"[Digest] far-future year guard demoted {_ffn} "
                          f"unyeared far-future date(s) for {user_email}")
            except Exception as e:
                print(f"[Digest] far-future year guard skipped (non-fatal): {e}")

        # Auto-discovery, three paths. REMOVED fleet-wide (founder decision,
        # 2026-08-03) — the "That's my kid" suggestion feature is gone from
        # Settings > Children (web_server.settings_children forces
        # suggestions=[] and never queries list_pending_discovered_kids), so
        # generating rows nobody will ever see is pure waste: a Claude call
        # per digest (Path 2) plus writes for every unrecognized name. Kept
        # as a hard skip rather than deleted so the ~150 lines of working
        # logic below are not lost if the feature is ever revived — see git
        # history for the prior behavior. Not a flag: this was a product
        # decision to kill the feature, not a shadow test.
        _DISCOVERY_REMOVED = True
        if not _DISCOVERY_REMOVED:
            # Each path is wrapped in its own try/except so a failure in one
            # does NOT prevent the others from running. Path 3 reads the
            # database, so it runs unconditionally on every digest run, even
            # on quiet email days. Paths 1 and 2 depend on current-batch
            # parser output, so they only run when at least one kid email
            # arrived.
            #   1. PARSER-PROMOTED: any child name the parser already
            #      assigned to an event/action/item that's NOT in the
            #      registered list.
            #   2. CLAUDE DISCOVERY: separate Claude call against
            #      institutional emails for names the parser didn't surface
            #      itself.
            #   3. HISTORICAL: pending_events from past runs (including PDF
            #      uploads, which never pass through the email parser).
            # Before any of those, expire stale pending suggestions so a
            # name that's been ignored for too long stops sitting at the
            # top of every digest.
            try:
                expired_count = db.expire_old_discovered_kids(user_id, days=14)
                if expired_count:
                    print(f"[Discovery] Auto-expired {expired_count} stale pending suggestion(s) for {user.get('email')}")
            except Exception as e:
                print(f"[Discovery] Expiry skipped (non-fatal): {e}")

            from collections import Counter, defaultdict
            promoted_counts = Counter()
            promoted_subjects = defaultdict(list)
            promoted_schools = {}  # name -> first non-empty school inference
            discoveries = []

            # Path 1 — promote parser-assigned names. Only meaningful when
            # the parser actually ran (emails arrived this batch).
            if emails:
                try:
                    bucket = (
                        parsed_data.get('events', [])
                        + parsed_data.get('action_items', [])
                        + parsed_data.get('schedule_changes', [])
                        + parsed_data.get('items_to_bring', [])
                    )
                    # Defensive: only promote names that came from institutional
                    # source emails. If the parser ever misattributes an event
                    # to a classmate's name (despite prompt rules saying not to),
                    # we don't want that name surfacing as a child suggestion.
                    from kid_discovery import PERSONAL_DOMAINS, INVITATION_DOMAINS
                    import re as _re_inst
                    def _source_is_institutional(it):
                        sender = (it.get('source_sender') or '').lower()
                        if not sender:
                            return False
                        m = _re_inst.search(r'@([\w.-]+)', sender)
                        if not m:
                            return False
                        domain = m.group(1).strip('>').strip()
                        if domain in PERSONAL_DOMAINS:
                            return False
                        if any(domain == d or domain.endswith('.' + d) for d in INVITATION_DOMAINS):
                            return False
                        return True

                    for item in bucket:
                        raw = (item.get('child') or '').strip()
                        if not raw:
                            continue
                        if raw.lower() in ('family', 'both', 'unknown', ''):
                            continue
                        if _is_known_kid_name(raw, known_kid_aliases):
                            continue
                        if not _source_is_institutional(item):
                            continue
                        promoted_counts[raw] += 1
                        subj = (item.get('source_subject_full')
                                or item.get('source_subject')
                                or item.get('title')
                                or item.get('task')
                                or '').strip()
                        if subj and subj not in promoted_subjects[raw]:
                            promoted_subjects[raw].append(subj)
                        # Cheap school inference from sender domain when available.
                        # SKIP personal email domains — a parent forwarding a school
                        # email from their gmail.com isn't telling us the kid goes
                        # to "Gmail". Better to leave inferred_school empty than to
                        # show meaningless labels like "from Gmail" in the digest.
                        sender = (item.get('source_sender') or '').lower()
                        if raw not in promoted_schools and sender:
                            import re as _re
                            m = _re.search(r'@([\w.-]+)', sender)
                            if m:
                                domain = m.group(1).strip('>').strip()
                                is_personal = domain in PERSONAL_DOMAINS or any(
                                    domain == d or domain.endswith('.' + d) for d in INVITATION_DOMAINS
                                )
                                if not is_personal:
                                    label = domain.split('.')[0]
                                    if label and label not in ('mail', 'no', 'noreply', 'info', 'admin'):
                                        promoted_schools[raw] = label.replace('-', ' ').title()

                    for name, count in promoted_counts.items():
                        db.upsert_discovered_kid(
                            user_id=user_id,
                            name=name,
                            inferred_school=promoted_schools.get(name),
                            sample_subjects=promoted_subjects[name][:3],
                        )
                    if promoted_counts:
                        print(f"[Discovery] Promoted {len(promoted_counts)} parser-assigned kid name(s) for {user.get('email')}: {list(promoted_counts.keys())}")
                except Exception as e:
                    print(f"[Discovery Path 1] Skipped (non-fatal): {e}")

            # Path 2 — Claude discovery on institutional emails (covers
            # cases where the parser didn't pull out a kid name itself).
            # SKIP this path when Path 1 already produced suggestions:
            # in practice Path 1 covers the vast majority of cases, and
            # avoiding the extra Claude call (~30s) keeps the per-digest
            # latency safely under gunicorn's 240s worker timeout.
            if emails:
                try:
                    if not promoted_counts:
                        from kid_discovery import discover_kids_from_emails
                        raw_discoveries = discover_kids_from_emails(emails, known_kid_aliases)
                        # Second-pass filter: discover_kids_from_emails only
                        # checks the raw name string against the skip set;
                        # _is_known_kid_name additionally checks the
                        # first-token-of-raw, which catches "Vivienne Davis"
                        # against alias set {vivienne, ...}.
                        discoveries = [d for d in raw_discoveries
                                       if not _is_known_kid_name(d.get('name'), known_kid_aliases)]
                        for d in discoveries:
                            db.upsert_discovered_kid(
                                user_id=user_id,
                                name=d['name'],
                                inferred_school=d.get('inferred_school'),
                                sample_subjects=d.get('sample_subjects') or [],
                            )
                        if discoveries:
                            print(f"[Discovery] Claude-found {len(discoveries)} additional suggestion(s) for {user.get('email')}")
                    else:
                        print(f"[Discovery] Path 2 skipped (Path 1 already produced {len(promoted_counts)} suggestion(s))")
                except Exception as e:
                    print(f"[Discovery Path 2] Skipped (non-fatal): {e}")

            # Path 3 — historical pending_events. Catches kids whose names
            # appeared in events from previous digest runs OR from PDF
            # uploads (which never go through the email parser). Runs
            # unconditionally, even when no emails arrived this batch:
            # this path reads the database, not the email batch.
            try:
                already_known = (
                    known_kid_aliases
                    | {n.lower() for n in promoted_counts}
                    | {(d.get('name') or '').lower() for d in discoveries if d.get('name')}
                )
                historical_names = db.get_distinct_pending_child_names(user_id)
                # Real per-kid event counts so Path 3 names rank fairly
                # against Path 1 names. Historical kids with 47 events
                # used to all rank as mention_count=1 — losing the
                # surfacing-cap shootout to any 24h-batch kid mentioned
                # twice. This restores the historical signal weight.
                event_counts = db.count_pending_events_per_child(user_id) or {}
                historical_added = []
                for name in historical_names:
                    if _is_known_kid_name(name, already_known):
                        continue
                    # Pass empty sample_subjects so the settings UI doesn't
                    # render a fake "Past event: X's activities" line as if
                    # it were a real email subject.
                    db.upsert_discovered_kid(
                        user_id=user_id,
                        name=name,
                        inferred_school=None,  # we don't keep school context on pending_events
                        sample_subjects=[],
                    )
                    # Bump mention_count to the actual pending_events
                    # frequency. MAX semantics — never decreases.
                    real_count = event_counts.get((name or '').strip().lower(), 0)
                    if real_count > 1:
                        db.update_discovered_kid_mention_count(user_id, name, real_count)
                    historical_added.append((name, real_count))
                if historical_added:
                    summary = ', '.join(f'{n}({c})' for n, c in historical_added)
                    print(f"[Discovery] Historical pending_events surfaced {len(historical_added)} kid(s) for {user.get('email')}: {summary}")
            except Exception as e:
                print(f"[Discovery Path 3] Skipped (non-fatal): {e}")

        # Persist action items and filter out done ones (before summary generation)
        base_url = config.get('web_server', {}).get('base_url', 'https://dailynest.io')
        _persist_and_filter_action_items(db, parsed_data, user_id, base_url,
                                         source_emails=emails)

        # Durable open to-dos (Findings #3/#16): re-load every still-open to-do
        # (not done, not dismissed, not past) and merge into this run's actions,
        # deduped by task text. Mirrors how coming_up events are loaded from the
        # DB — without this, an open RSVP/form scanned days ago vanishes after
        # its single scan day. The merged items still flow through the dismiss
        # pass + render filters below. Fail-soft.
        #
        # HELD (founder paused 2026-06-03): on real data this resurfaces stale
        # undated party RSVPs repeatedly ("understand the examples before adding
        # noise"). The agreed-but-unshipped refinement is dated-only resurfacing
        # + per-row Dismiss controls. Gated OFF by default behind the shared
        # TODO_LIST_ENABLED flag (same flag gates the "Ongoing" undated render
        # section in digest_sender) so the whole to-do-list surface ships dark
        # and flips on together. Turn on only after the dated-only filter lands.
        #
        # TODO_SURFACE (2026-06-30): the dated-to-do surface needs the SAME
        # durable re-load so a dated to-do scanned days ago keeps showing as a
        # "To do" row until handled — without it, un-promoting (PART 2) would let
        # a dated to-do vanish the day after it was scanned (the durability that
        # promotion-to-pending_events used to provide). For TODO_SURFACE users we
        # resurface DATED open to-dos ONLY (undated = noise per founder intent;
        # they're discarded at the section split anyway). TODO_LIST_ENABLED keeps
        # its original all-open-actions behavior so its path stays byte-identical.
        _todo_list_on = os.environ.get('TODO_LIST_ENABLED', '').strip().lower() in (
            '1', 'true', 'yes', 'on')
        try:
            from todo_promotion import todo_surface_enabled as _todo_surface_enabled
            _todo_surface_on = (_todo_surface_enabled(user_email)
                                or bool(force_todo_surface))
        except Exception:
            _todo_surface_on = bool(force_todo_surface)
        if _todo_list_on or _todo_surface_on:
            try:
                # USER_LOCAL_AS_OF (default OFF): parent-local anchor day, so a
                # to-do due TODAY isn't read as overdue on an evening digest.
                # This getter's overdue grace is 0 by founder rule, so nothing
                # else absorbs the skew. OFF -> None -> byte-identical.
                _durable_open = db.get_open_action_items(
                    user_id, as_of=_user_local_as_of(user_tz)) or []
                if _todo_surface_on and not _todo_list_on:
                    # Dated rows always resurface. Undated rows resurface ONLY
                    # when they pass the SHARED 'On your list' membership test
                    # (todo_promotion.on_your_list_member: parent_actionable==1
                    # + not admin-residue vetoed) — the exact set the render
                    # filter and the /done open_count use, so all three agree.
                    from todo_promotion import on_your_list_member as _oyl_member
                    _durable_open = [
                        r for r in _durable_open
                        if (r.get('deadline') or '').strip()
                        or _oyl_member(r)
                    ]
                parsed_data['action_items'] = _merge_durable_open_actions(
                    parsed_data.get('action_items', []),
                    _durable_open,
                )
            except Exception as _dur_e:
                print(f"[Digest] durable open-actions merge failed (non-fatal): {_dur_e}")

            # TODO_HYGIENE (2026-07-12, founder-ordered items 7 + 9, ONE flag):
            # after the undated to-dos are assembled, quiet the two founder-named
            # noise classes on the 'On your list' surface. Both are recoverable
            # hides (reason on the persisted row + drop from this run's list), so
            # a wrongly-hidden row still lives in the timeline. Fully fail-open:
            # any error leaves parsed_data untouched. Gate default OFF.
            try:
                from todo_hygiene import apply_todo_hygiene
                apply_todo_hygiene(db, user_id, parsed_data)
            except Exception as _hyg_e:
                print(f"[todo-hygiene] pipeline pass skipped (non-fatal): {_hyg_e}")

        # Persist freshly-parsed events to pending_events so On Deck has
        # a stable event_id the picker URL can resolve. add_pending_event
        # already does fuzzy dedup against the same user+date+title and
        # returns the existing event_id when a duplicate is found, so
        # this is safe to run on every digest without growing the table
        # or splitting assignments across re-parses.
        #
        # Per-event try/except: a malformed event (e.g., a non-string
        # value that breaks .strip() in the prep block) must not kill
        # the rest of the loop. Previous shape used an outer try/except
        # that ate any prep-time exception and silently skipped every
        # subsequent event — they still landed in child_history via
        # save_history_items below, leaving pending_events orphans
        # whose affordance buttons silently dropped at render time.
        today_str_persist = today_iso(user_tz)  # V11: parent-local day, not server UTC
        # HALF C: durable counter for the date-stripped class (ungated,
        # measurement-only, fail-soft). Must run BEFORE the persist loop so it
        # counts what the guards produced, not what survived persistence.
        _log_date_stripped_events(db, user_id, user_email, parsed_data)
        for event in parsed_data.get('events', []) or []:
            try:
                e_date = (event.get('date') or '').strip()
                # UNDATED_EVENT_PERSIST — verbatim port of the shape
                # forward_in.py:575-586 already ships. A guard-stripped event
                # (date_provenance.strip_guessed_dates /
                # demote_implausible_session_dates /
                # claude_parser._mark_event_date_to_confirm) carries
                # _date_stripped with an emptied date. It must SURVIVE as an
                # undated pending_events row (start_time='' -> the digest's
                # "Date to confirm" surface), not be dropped by the empty-date
                # skip below — without a row it has no event_id, can't reach
                # the Hidden footer, can't be un-hidden, and can never re-enter
                # a later digest, because the source email is already in
                # processed_emails and is never re-parsed. Any OTHER empty-date
                # event (one that never had a date) still skips exactly as
                # before, and a real past date still skips. Flag OFF never
                # takes the branch, so behavior is byte-identical.
                date_stripped = (bool(event.get('_date_stripped'))
                                 and _undated_event_persist_enabled())
                if not e_date and not date_stripped:
                    continue
                if e_date and e_date[:10] < today_str_persist:
                    continue
                start_time = '' if date_stripped else e_date
                title = (event.get('title') or '').strip() or 'Event'
                memory_type = (event.get('memory_type') or 'durable').strip().lower()
                if memory_type not in ('durable', 'milestone', 'transactional'):
                    memory_type = 'durable'
                persisted_id = db.add_pending_event(
                    event_id=str(uuid.uuid4()),
                    title=title,
                    start_time=start_time,
                    end_time=event.get('end_date'),
                    description=event.get('description') or '',
                    all_day=event.get('all_day', True),
                    child_name=event.get('child'),
                    source_email_id=event.get('gmail_id') or '',
                    source_mailbox_user_id=_source_mailbox_for_row(event, emails),
                    source_subject=event.get('source_subject_full') or event.get('source_subject') or '',
                    source_sender=event.get('source_sender') or '',
                    user_id=user_id,
                    memory_type=memory_type,
                    activity_type=_normalize_activity_type(event.get('activity_type')),
                    priority=bool(event.get('priority')),
                    thread_id=event.get('thread_id') or '',
                    event_group_id=event.get('event_group_id'),
                    date_authority=_date_auth_of(event),
                    attribution_evidence=event.get('_attribution_evidence'),
                    date_stripped=date_stripped,
                    door_kid_source=_door_kid_source_of(event),
                )
                if persisted_id:
                    event['event_id'] = persisted_id
            except Exception as inner:
                import traceback as _tb
                _title = ''
                _date = ''
                _src = ''
                _kid = None
                try:
                    if isinstance(event, dict):
                        _title = (event.get('title') or '').strip() or 'Event'
                        _date = (event.get('date') or '').strip()
                        _src = event.get('gmail_id') or ''
                        _kid = event.get('child')
                except Exception:
                    pass
                print(
                    f"[Digest persist-fail event] uid={user_id} "
                    f"title={_title!r} kid={_kid!r} "
                    f"date={_date!r} src_email={_src!r} "
                    f"exc_type={type(inner).__name__} exc={inner!r}"
                )
                _tb.print_exc()
                continue

        # B-10: persist hidden events (grade-mismatch and future filters)
        # with hidden_at + hidden_reason flags. They DON'T render in the
        # normal digest body, but they DO show up in the
        # "We hid the following items..." footer with an Add button
        # per row that clears the hidden flag.
        # Same persist shape as the visible-events loop above; the only
        # difference is the mark_event_hidden call after add_pending_event.
        for h_event in parsed_data.get('_hidden_events', []) or []:
            try:
                e_date = (h_event.get('date') or '').strip()
                # Same UNDATED_EVENT_PERSIST gate as the visible-events loop
                # above. Leaving it out would keep guard-stripped events out of
                # the Hidden footer entirely — the one surface that makes a
                # wrong hide recoverable.
                date_stripped = (bool(h_event.get('_date_stripped'))
                                 and _undated_event_persist_enabled())
                if not e_date and not date_stripped:
                    continue
                if e_date and e_date[:10] < today_str_persist:
                    continue
                start_time = '' if date_stripped else e_date
                title = (h_event.get('title') or '').strip() or 'Event'
                memory_type = (h_event.get('memory_type') or 'durable').strip().lower()
                if memory_type not in ('durable', 'milestone', 'transactional'):
                    memory_type = 'durable'
                persisted_id = db.add_pending_event(
                    event_id=str(uuid.uuid4()),
                    title=title,
                    start_time=start_time,
                    end_time=h_event.get('end_date'),
                    description=h_event.get('description') or '',
                    all_day=h_event.get('all_day', True),
                    child_name=h_event.get('child'),
                    source_email_id=h_event.get('gmail_id') or '',
                    source_mailbox_user_id=_source_mailbox_for_row(h_event, emails),
                    source_subject=h_event.get('source_subject_full') or h_event.get('source_subject') or '',
                    source_sender=h_event.get('source_sender') or '',
                    user_id=user_id,
                    memory_type=memory_type,
                    activity_type=_normalize_activity_type(h_event.get('activity_type')),
                    priority=bool(h_event.get('priority')),
                    thread_id=h_event.get('thread_id') or '',
                    event_group_id=h_event.get('event_group_id'),
                    date_authority=_date_auth_of(h_event),
                    attribution_evidence=h_event.get('_attribution_evidence'),
                    date_stripped=date_stripped,
                    door_kid_source=_door_kid_source_of(h_event),
                )
                if persisted_id:
                    reason = h_event.get('_filter_reason') or 'unknown'
                    db.mark_event_hidden(user_id, persisted_id, reason)
                    h_event['event_id'] = persisted_id
            except Exception as inner:
                print(f"[Digest persist-fail hidden_event] uid={user_id} exc={inner!r}")
                continue

        for h_act in parsed_data.get('_hidden_actions', []) or []:
            try:
                task = (h_act.get('task') or '').strip()
                if not task:
                    continue
                action_id = db.add_action_item(
                    item_id=str(uuid.uuid4()),
                    task=task,
                    user_id=user_id,
                    deadline=h_act.get('deadline'),
                    urgency=h_act.get('urgency', 'low'),
                    child_name=h_act.get('child'),
                    source_email_id=h_act.get('gmail_id') or '',
                    source_mailbox_user_id=_source_mailbox_for_row(h_act, emails),
                    source_subject=h_act.get('source_subject_full') or '',
                    item_type='action',
                    activity_type=_normalize_activity_type(h_act.get('activity_type')),
                    priority=bool(h_act.get('priority')),
                    thread_id=h_act.get('thread_id') or '',
                    event_group_id=h_act.get('event_group_id'),
                    parent_actionable=h_act.get('parent_actionable'),
                    attribution_evidence=h_act.get('_attribution_evidence'),
                    door_kid_source=_door_kid_source_of(h_act),
                )
                if action_id:
                    reason = h_act.get('_filter_reason') or 'unknown'
                    db.mark_action_hidden(user_id, action_id, reason)
                    h_act['_action_id'] = action_id
            except Exception as inner:
                print(f"[Digest persist-fail hidden_action] uid={user_id} exc={inner!r}")
                continue

        for h_bring in parsed_data.get('_hidden_brings', []) or []:
            try:
                text = (h_bring.get('item') or '').strip()
                if not text:
                    continue
                action_id = db.add_action_item(
                    item_id=str(uuid.uuid4()),
                    task=text,
                    user_id=user_id,
                    deadline=h_bring.get('date_needed'),
                    urgency='low',
                    child_name=h_bring.get('child'),
                    source_email_id=h_bring.get('gmail_id') or '',
                    source_mailbox_user_id=_source_mailbox_for_row(h_bring, emails),
                    source_subject=h_bring.get('source_subject_full') or '',
                    item_type='bring',
                    activity_type='admin',
                    priority=bool(h_bring.get('priority')),
                    thread_id=h_bring.get('thread_id') or '',
                    event_group_id=h_bring.get('event_group_id'),
                    attribution_evidence=h_bring.get('_attribution_evidence'),
                    door_kid_source=_door_kid_source_of(h_bring),
                )
                if action_id:
                    reason = h_bring.get('_filter_reason') or 'unknown'
                    db.mark_action_hidden(user_id, action_id, reason)
                    h_bring['_action_id'] = action_id
            except Exception as inner:
                print(f"[Digest persist-fail hidden_bring] uid={user_id} exc={inner!r}")
                continue

        # Dismiss filter: when the parser re-extracts a previously-dismissed
        # event, add_pending_event's fuzzy dedup correctly resolves it back
        # to the existing event_id (keeps Dismiss URLs valid across runs).
        # Without this filter the in-memory event survives into the digest
        # render — the user's Dismiss click would be silently overwritten on
        # every subsequent run. Symmetric with the is_action_dismissed
        # filter above on parsed_data['action_items'].
        try:
            kept_events = []
            dropped_dismissed = 0
            for e in parsed_data.get('events', []) or []:
                eid = e.get('event_id')
                if eid and db.is_event_dismissed(eid):
                    dropped_dismissed += 1
                    continue
                kept_events.append(e)
            if dropped_dismissed:
                parsed_data['events'] = kept_events
                print(
                    f"[Digest] dropped {dropped_dismissed} previously-"
                    f"dismissed event(s) for uid={user_id}"
                )
        except Exception as e:
            print(f"[Digest] dismissed-event filter failed (non-fatal): {e}")

        # Persist schedule_changes to pending_events with memory_type
        # 'schedule_change' so each row in the red-flag schedule-change
        # block gets a stable event_id. Unlocks the full affordance
        # treatment on schedule changes (Edit, Dismiss, Who's got it?,
        # See email, + Calendar) — same learning loop we run on regular
        # events. The renderer reads memory_type and filters
        # schedule_change rows out of the regular event list so they
        # appear only in the schedule-change block at the top.
        # Per-event try/except for the same reason as the events block
        # above: one malformed row must not silently skip the rest of
        # the loop. Defense in depth — the schedule_changes path didn't
        # show outer-try hits in 48h of prod logs, but the failure mode
        # is structurally identical so the fix shape matches.
        today_str_sc = today_iso(user_tz)  # V11: parent-local day, not server UTC
        for sc in parsed_data.get('schedule_changes', []) or []:
            try:
                change_text = (sc.get('change') or '').strip()
                if not change_text:
                    continue
                sc_date = (sc.get('date') or '').strip()
                if not sc_date or sc_date[:10] < today_str_sc:
                    continue
                # Stitch new_time into start_time so the persisted event
                # carries the corrected time — the calendar URL the row
                # builds at render time reflects that.
                new_time = (sc.get('new_time') or '').strip()
                start_time = sc_date
                if new_time and 'T' not in start_time and ' ' not in start_time:
                    try:
                        import re as _re_t
                        m = _re_t.match(r'^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$',
                                         new_time, _re_t.IGNORECASE)
                        if m:
                            hh = int(m.group(1))
                            mm = int(m.group(2) or 0)
                            mer = (m.group(3) or '').lower()
                            if mer == 'pm' and hh < 12:
                                hh += 12
                            elif mer == 'am' and hh == 12:
                                hh = 0
                            start_time = f"{sc_date[:10]} {hh:02d}:{mm:02d}"
                    except Exception:
                        pass
                persisted_id = db.add_pending_event(
                    event_id=str(uuid.uuid4()),
                    title=change_text,
                    start_time=start_time,
                    end_time=None,
                    description=change_text,
                    all_day=(' ' not in start_time and 'T' not in start_time),
                    child_name=sc.get('child'),
                    source_email_id=sc.get('gmail_id') or '',
                    source_mailbox_user_id=_source_mailbox_for_row(sc, emails),
                    source_subject=sc.get('source_subject_full') or sc.get('source_subject') or '',
                    source_sender=sc.get('source_sender') or '',
                    user_id=user_id,
                    memory_type='schedule_change',
                    activity_type='school',
                    priority=bool(sc.get('priority')),
                    thread_id=sc.get('thread_id') or '',
                    event_group_id=sc.get('event_group_id'),
                    date_authority=_date_auth_of(sc),
                    door_kid_source=_door_kid_source_of(sc),
                )
                if persisted_id:
                    sc['event_id'] = persisted_id
            except Exception as inner:
                import traceback as _tb
                _change = ''
                _date = ''
                _src = ''
                _kid = None
                try:
                    if isinstance(sc, dict):
                        _change = (sc.get('change') or '').strip()
                        _date = (sc.get('date') or '').strip()
                        _src = sc.get('gmail_id') or ''
                        _kid = sc.get('child')
                except Exception:
                    pass
                print(
                    f"[Digest persist-fail schedule_change] uid={user_id} "
                    f"title={_change!r} kid={_kid!r} "
                    f"date={_date!r} "
                    f"src_email={_src!r} "
                    f"exc_type={type(inner).__name__} exc={inner!r}"
                )
                _tb.print_exc()
                continue

        # Same dismiss filter as the events block above, applied to
        # schedule_changes. These also flow through add_pending_event so
        # a dismissed schedule_change re-extracted from a follow-up email
        # would otherwise re-render forever.
        try:
            kept_sc = []
            dropped_sc_dismissed = 0
            for s in parsed_data.get('schedule_changes', []) or []:
                sid = s.get('event_id')
                if sid and db.is_event_dismissed(sid):
                    dropped_sc_dismissed += 1
                    continue
                kept_sc.append(s)
            if dropped_sc_dismissed:
                parsed_data['schedule_changes'] = kept_sc
                print(
                    f"[Digest] dropped {dropped_sc_dismissed} previously-"
                    f"dismissed schedule_change(s) for uid={user_id}"
                )
        except Exception as e:
            print(
                f"[Digest] dismissed-schedule_change filter failed "
                f"(non-fatal): {e}"
            )

        _retain_selected_native_sources(db, user_id, parsed_data, emails)

        # Fetch upcoming events from pending_events for "Coming Up" section
        parsed_data.setdefault('_undated_carryover', [])
        try:
            # USER_LOCAL_AS_OF (default OFF): the Coming Up source. This is the
            # load-bearing one — it filters BEFORE the renderer, so the
            # renderer's correct per-user bucketing cannot rescue a row this
            # already dropped. OFF -> None -> byte-identical.
            upcoming = db.get_week_ahead_events(
                user_id, as_of=_user_local_as_of(user_tz))
            # UNDATED_EVENT_PERSIST render half. get_week_ahead_events now also
            # returns guard-stripped rows (start_time='' AND date_stripped=1)
            # for 30 days (matching cleanup_old_records' own tombstone cutoff,
            # so there's no dead zone between "still carried" and "tombstoned
            # into the Hidden footer"). They must NOT ride the Coming Up path
            # — every pass below (dup-vs-today by date, cultural collapse, the
            # near/far cap) keys off a date these rows deliberately don't
            # have, and the renderer would have to invent a day for them. So
            # they are split off HERE, before any of it, into their own key
            # that only _v2_render_undated_block reads. That gives them the
            # SAME "Date to confirm" surface a freshly-stripped event gets on
            # day 0, which is the whole point: one digest becomes every
            # digest for 30 days.
            # OFF, the query returns no such rows and this is a no-op.
            _undated_carryover = []
            if _undated_event_persist_enabled():
                _undated_carryover = [
                    e for e in upcoming
                    if not (e.get('start_time') or '').strip()]
                if _undated_carryover:
                    upcoming = [e for e in upcoming
                                if (e.get('start_time') or '').strip()]
                    print(f"[undated-carryover] uid={user_id} "
                          f"resurfaced={len(_undated_carryover)}")
            parsed_data['_undated_carryover'] = _undated_carryover
            # Build per-date sets of normalized titles + word-sets for today's
            # events so we can suppress fuzzy duplicates in Coming Up. The old
            # version used strict-string match, which let "VV's 8th Birthday
            # Party" and "VV's 8th Birthday at climbing gym" both render on
            # the same day. Now we collapse anything with substring or 60%+
            # word-overlap on the same date.
            from database import _normalize_event_title
            stop = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}
            today_by_date = {}  # date -> list of (norm_title, word_set)
            for e in parsed_data.get('events', []):
                date = (e.get('date') or '').strip()[:10]
                norm = _normalize_event_title(e.get('title') or '')
                words = set(norm.split()) - stop
                today_by_date.setdefault(date, []).append((norm, words))

            def _is_dup_of_today(upcoming_event):
                date = (upcoming_event.get('start_time') or '').strip()[:10]
                if date not in today_by_date:
                    return False
                norm = _normalize_event_title(upcoming_event.get('title') or '')
                words = set(norm.split()) - stop
                for tnorm, twords in today_by_date[date]:
                    if not tnorm or not norm:
                        continue
                    if tnorm in norm or norm in tnorm:
                        return True
                    if not words or not twords:
                        continue
                    shorter = min(len(words), len(twords))
                    if len(words & twords) >= max(2, shorter * 0.6):
                        return True
                return False

            coming_up = [e for e in upcoming if not _is_dup_of_today(e)]

            # Drop events from senders the user has blocked (e.g. an adult
            # cultural institution like Lincoln Center). block_sender only
            # excludes FUTURE scans; this also suppresses already-stored events
            # from a now-blocked sender/domain. Matches by sender email
            # substring or domain.
            try:
                _blk_emails = {(b.get('sender_email') or '').lower()
                               for b in (db.get_blocked_senders(user_id) or [])}
                _blk_domains = {(b.get('domain') or '').lower()
                                for b in (db.get_blocked_domains(user_id) or [])}
                if _blk_emails or _blk_domains:
                    import re as _re_blk

                    def _sender_blocked(e):
                        s = (e.get('source_sender') or '').lower()
                        if not s:
                            return False
                        if any(be and be in s for be in _blk_emails):
                            return True
                        m = _re_blk.search(r'@([\w.-]+)', s)
                        dom = (m.group(1).strip('>').strip() if m else '')
                        return any(bd and (dom == bd or dom.endswith('.' + bd))
                                   for bd in _blk_domains)
                    coming_up = [e for e in coming_up if not _sender_blocked(e)]
            except Exception as _be:
                print(f"[Digest] blocked-sender filter skipped: {_be}")

            # Re-apply school routing to Coming Up. Old pending_events rows
            # may have been tagged for the wrong kid back when the parser
            # wasn't strict about cross-school routing — this catches them
            # at display time using the persisted source_subject /
            # source_sender (newly-saved rows have these; legacy rows are
            # left alone since the validator can't second-guess without
            # source data). Works even on quiet days when the main parser
            # never instantiated, by creating a lightweight validator
            # instance on demand.
            try:
                kids_for_validator = [c for c in db.get_user_children(user_id) if c.get('name')]
                if kids_for_validator and any(
                    (e.get('source_subject') or e.get('source_sender')) for e in coming_up
                ):
                    validator = ClaudeParser(
                        known_children=kids_for_validator,
                        user_id=user_id,
                        db=db,
                    )
                    coming_up = validator._enforce_school_routing(coming_up)
                    # Early-childhood "look around": a color-room / nursery item
                    # goes to the single nursery-age kid (corrects a stored
                    # wrong-sibling tag, e.g. "Red Room" -> Julian, not Mason).
                    try:
                        from attribution_rules import route_early_childhood
                        route_early_childhood(coming_up, kids_for_validator, item_kind='event')
                    except Exception as _e:
                        print(f"[Digest] Coming Up early-childhood routing skipped: {_e}")
                    # Render-time shared-camp fan-out (default-OFF, SHARED_CAMP_FANOUT).
                    # Stored whole-camp rows (e.g. a Camp Ramapo 'Water Day') were
                    # parsed back before the flag/fan-out existed and tagged to ONE
                    # kid at random. The fresh-parse fan-out never re-touches durable
                    # coming_up rows, so re-run it here over the resurfaced list: a
                    # camp-WIDE item from a camp that 2+ registered kids attend gets
                    # ALL attending kids (comma-joined -> side-by-side pills). The
                    # function leaves kid-named items alone and is fail-open inside.
                    try:
                        from claude_parser import _shared_camp_fanout_enabled
                        if _shared_camp_fanout_enabled():
                            from attribution_rules import apply_shared_camp_fanout
                            _fanned = apply_shared_camp_fanout(
                                {'coming_up': coming_up}, kids_for_validator)
                            if _fanned:
                                print(f"[Digest] Coming Up shared-camp fan-out: {_fanned} whole-camp event(s) attributed to all attending siblings")
                    except Exception as _fe:
                        print(f"[Digest] Coming Up shared-camp fan-out skipped: {_fe}")
            except Exception as e:
                print(f"[Digest] Coming Up school-routing skipped: {e}")

            # Collapse a cultural "season" email that exploded into many events
            # (e.g. a Lincoln Center brochure -> ~10 performances). When ONE
            # source email contributes >=3 events that are ALL Family (no
            # registered kid) AND none are all-school notices, keep only the
            # soonest one. Real ECFS all-school events (is_all_school_title) and
            # any kid-attributed event are never touched. Founder 2026-05-31:
            # "if it's one event fine ... but this is a lot."
            try:
                from attribution_rules import is_all_school_title as _is_all_school
                _cu_kids = {(c.get('name') or '').strip().lower()
                            for c in (db.get_user_children(user_id) or []) if c.get('name')}
                _by_src = {}
                for _e in coming_up:
                    _sid = (_e.get('source_email_id') or '').strip()
                    if _sid:
                        _by_src.setdefault(_sid, []).append(_e)

                try:
                    from link_fetcher import _looks_like_camp as _cu_looks_camp
                except Exception:
                    _cu_looks_camp = lambda *a, **k: False

                def _cu_is_cultural(_e):
                    # NEVER collapse CAMP events. A camp guide legitimately yields
                    # many Family-attributed dated specials (theme days, sessions,
                    # closures) from ONE email — structurally identical to a
                    # cultural brochure, but it's the core value, not noise. The
                    # collapse was built for Lincoln-Center-style series only.
                    if (_e.get('activity_type') or '').lower() == 'camp':
                        return False
                    if _cu_looks_camp(_e.get('source_sender') or '', _e.get('title') or '', ''):
                        return False
                    _ch = (_e.get('child_name') or '').strip().lower()
                    return (_ch in ('', 'family', 'both', 'unknown')
                            and not _is_all_school(_e.get('title') or ''))

                _cu_drop = set()
                for _sid, _evs in _by_src.items():
                    if len(_evs) >= 3 and all(_cu_is_cultural(_e) for _e in _evs):
                        for _e in sorted(_evs, key=lambda e: e.get('start_time') or '')[1:]:
                            _cu_drop.add(id(_e))
                if _cu_drop:
                    coming_up = [_e for _e in coming_up if id(_e) not in _cu_drop]
                    print(f"[Digest] collapsed {len(_cu_drop)} cultural-series events "
                          f"from shared source email(s)")
            except Exception as _ce:
                print(f"[Digest] season-collapse skipped: {_ce}")

            # Merge same-day fragments of ONE event that share a title prefix
            # (e.g. "Family Friday - give cards" + "Family Friday - Publishing
            # Party" on Jun 5 -> one row, keeping the richest description). Same
            # date + same 2-word title start is a strong same-event signal;
            # different honorees ("Charlie's" vs "Celina's") never share a
            # prefix, so this can't merge two genuinely different things.
            try:
                import re as _re_pfx
                def _pfx2(t):
                    ws = _re_pfx.sub(r'[^a-z0-9 ]', ' ', (t or '').lower()).split()
                    return ' '.join(ws[:2]) if len(ws) >= 2 else ''
                _pgroups = {}
                for _e in coming_up:
                    _d = (_e.get('start_time') or '')[:10]
                    _p = _pfx2(_e.get('title'))
                    if _d and _p:
                        _pgroups.setdefault((_d, _p), []).append(_e)
                _pdrop = set()
                for _key, _evs in _pgroups.items():
                    if len(_evs) < 2:
                        continue
                    for _e in sorted(_evs, key=lambda e: len(e.get('description') or ''),
                                     reverse=True)[1:]:
                        _pdrop.add(id(_e))
                if _pdrop:
                    coming_up = [_e for _e in coming_up if id(_e) not in _pdrop]
                    print(f"[Digest] merged {len(_pdrop)} same-day title-prefix fragment(s)")
            except Exception as _pe:
                print(f"[Digest] prefix-merge skipped: {_pe}")

            # NOTE: grade-mismatch filtering of resurfaced Coming Up events and
            # dismissed-thing suppression now happen ONCE in the canonical
            # assembly pass below (over the unified this-run + resurfaced set),
            # not as separate per-symptom passes here.
            coming_up.sort(key=lambda e: e.get('start_time') or '')
            # Cap, but NEVER cut a near-term (<=14d) item — the old flat [:10]
            # dropped Jun 7-9 store rows (Gabe, Celina, Closing Assembly) before
            # the renderer's completeness floor could see them. Keep every
            # near-term row + fill to a 30 ceiling with the soonest of the rest.
            try:
                from time_utils import today_iso as _ti
                from datetime import datetime as _cdt, timedelta as _ctd
                _cu_today = _ti(user_tz) if 'user_tz' in dir() else _ti(None)
                _cu_horizon = (_cdt.strptime(_cu_today, '%Y-%m-%d') + _ctd(days=14)).strftime('%Y-%m-%d')
                _near = [e for e in coming_up if (e.get('start_time') or '')[:10] and (e.get('start_time') or '')[:10] <= _cu_horizon]
                _far = [e for e in coming_up if e not in _near]
                _kept = list(_near)
                for e in _far:
                    if len(_kept) >= 30:
                        break
                    _kept.append(e)
                parsed_data['coming_up'] = sorted(_kept, key=lambda e: e.get('start_time') or '')
            except Exception:
                parsed_data['coming_up'] = coming_up[:30]
        except Exception as e:
            print(f"[Digest] Warning: could not fetch upcoming events: {e}")
            parsed_data['coming_up'] = []

        # Same-event consolidation (2026-06-05). The SAME real-world event can
        # explode into several pending_events rows the existing dedup misses:
        # camp is exempt from collapse (to protect distinct theme days), and a
        # re-scanned invite drifts its parsed date. This pass groups same-event
        # facets -> one rich survivor (earliest/reschedule-aware date, kid-set
        # union, bus/packing folded into the description). Scoped so different-
        # date camp rows (theme days) NEVER merge. Runs for ALL users
        # (ramped 2026-06-05). See event_consolidation.py +
        # docs/superpowers/specs/2026-06-05-event-consolidation-design.md.
        # Fail-open: any error leaves parsed_data untouched.
        try:
            from event_consolidation import consolidate_event_lists
            _cel_kids = [c for c in (db.get_user_children(user_id) or [])
                         if c.get('name')]
            # today_iso (user's timezone) is a hard prerequisite for the
            # CAMP_SERIES_FOLD series semantics: without it a past-dated
            # member could become the survivor's visible date and the
            # renderer's fully-past skip would drop the whole series.
            try:
                from time_utils import today_iso as _cel_ti
                _cel_today = _cel_ti(user_tz) if 'user_tz' in dir() else _cel_ti(None)
            except Exception:
                _cel_today = None
            _removed = consolidate_event_lists(
                parsed_data, known_children=_cel_kids, today_iso=_cel_today)
            if _removed:
                print(f"[Digest] event-consolidation folded {_removed} "
                      f"duplicate row(s) for {user_email}")
        except Exception as _ce:
            print(f"[Digest] event-consolidation skipped (non-fatal): {_ce}")

        # HEALTHFORMS_UNSTICK (2026-06-30). A school health-forms email explodes
        # into ~20 near-identical "Log in to <portal> and complete/upload the
        # <FORM> for <kid>" rows (each form x kid, one due-date) that don't
        # consolidate, and each renders TWICE (a to-do promoted into an event +
        # its action twin) — tripping the >=6-same-source-same-day wall-hold
        # (digest_safety_gate.check_unfolded_source). Two deterministic passes on
        # parsed_data, gated behind one flag (allowlist OR env HEALTHFORMS_UNSTICK):
        #   PART C — _collapse_duplicate_actions_into_events drops each action twin
        #            whose same-day/shared-token/kid-ok EVENT twin exists (halves a
        #            promoted-to-do cluster; a lone action with no twin stays).
        #   PART B — subsume_healthforms drops the per-form EVENTS + ACTIONS a
        #            per-kid consolidated survivor subsumes, keyed strictly on
        #            (kid, due-date). See healthforms_unstick.py.
        # Fail-open: any error leaves parsed_data unchanged. Gate-OFF = byte-identical.
        try:
            import healthforms_unstick as _hfu
            if _hfu.enabled(user_email):
                _before = (len(parsed_data.get('events') or [])
                           + len(parsed_data.get('action_items') or []))
                _collapse_duplicate_actions_into_events(parsed_data)   # PART C
                _subsumed = _hfu.subsume_healthforms(parsed_data)      # PART B
                _after = (len(parsed_data.get('events') or [])
                          + len(parsed_data.get('action_items') or []))
                if _before != _after or _subsumed:
                    print(f"[healthforms-unstick] {_before}->{_after} event+action "
                          f"rows (subsumed={_subsumed}) for {user_email}")
        except Exception as _hfe:
            print(f"[healthforms-unstick] skipped (non-fatal): {_hfe}")

        # Tier B — semantic reconciliation (nest loose to-dos under their parent
        # event; merge timed-vs-timed duplicate events the deterministic pass can't).
        # GATED: allowlist + SEMANTIC_RECONCILE_ENABLED env flag (default OFF →
        # shadow; the dry-run preview endpoint is how we inspect before enabling).
        # Fail-open: any error leaves parsed_data untouched. Runs AFTER consolidate
        # so the AI only sees the deterministic residual. Spec:
        # docs/superpowers/specs/2026-06-06-tier-b-semantic-reconciliation-design.md
        try:
            import semantic_reconciliation as _sr
            if _sr.live_enabled(user_email):
                _ev_count = len(parsed_data.get('events') or []) + \
                    len(parsed_data.get('coming_up') or [])
                _todos = db.get_open_action_items(user_id) or []
                if _ev_count >= 2 and _todos:
                    _res = _sr.reconcile_semantically(
                        parsed_data, _todos, _sr.build_llm_call(), apply=True)
                    if _res.get('error'):
                        print(f"[Digest] semantic-reconcile non-fatal: {_res['error']}")
                    elif _res.get('rolled_back'):
                        print(f"[Digest] semantic-reconcile ROLLED BACK (never-drop "
                              f"guard) — would have dropped {_res['rolled_back']} for "
                              f"{user_email}; shipped un-folded")
                    else:
                        print(f"[Digest] semantic-reconcile nested="
                              f"{_res['applied']['nested']} merged="
                              f"{_res['applied']['merged']} for {user_email}")
        except Exception as _sre:
            print(f"[Digest] semantic-reconcile skipped (non-fatal): {_sre}")

        # New names heads-up: surface kids whose names FIRST appeared in
        # this 24h window. The digest renderer shows these above the
        # schedule-changes block as a "first time we've seen X — flag if
        # these aren't real" line, with a link back to /settings to
        # confirm or dismiss. Filtering on first_seen (not last_seen)
        # keeps stale pending discoveries from re-surfacing every day.
        # Failure is non-fatal.
        #
        # Roster-confirmation gate (Commit D, 2026-05-18): when the parent
        # has ticked "I've added all my kids" in onboarding (which stamps
        # users.roster_confirmed_at), suppress all in-digest discovery
        # surfacing. They told us the roster is complete; the daily digest
        # respects that. A periodic drip email re-ask mechanism is planned
        # (Notion roadmap P0 as of 2026-05-18) but not yet shipped — when
        # it lands it will be the customer-side path to update the roster.
        # The Settings page surface (web_server.py:2755 calls
        # list_pending_discovered_kids directly with apply_threshold=False)
        # is intentionally left intact as a safety valve for the rare
        # power-user who goes looking.
        parsed_data['new_names'] = []
        if not user.get('roster_confirmed_at'):
            try:
                cutoff = (datetime.now() - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
                pending_kids = db.list_pending_discovered_kids(user_id) or []
                new_names = []
                for k in pending_kids:
                    name = (k.get('name') or '').strip()
                    if not name:
                        continue
                    first_seen = (k.get('first_seen') or '').strip()
                    # SQLite TIMESTAMP DEFAULT CURRENT_TIMESTAMP stores
                    # UTC-naive strings — direct lexical comparison works.
                    if first_seen and first_seen < cutoff:
                        continue
                    # Surfacing gate (May 2026): require multi-sender OR
                    # multi-email evidence before suggesting a name. Catches
                    # the third-party single-email failure mode that surfaced
                    # "Ethan" from a memorial newsletter mentioning him 12
                    # times. See _surfacing_gate_pass for the rule + reasoning.
                    counts = db.get_discovery_signal_counts(user_id, name) or {}
                    de = counts.get('distinct_email_count', 0) or 0
                    ds = counts.get('distinct_sender_count', 0) or 0
                    if not _surfacing_gate_pass(de, ds):
                        print(
                            f"[Discovery] Suppressed {name!r} — fails surfacing gate "
                            f"(distinct_emails={de}, distinct_senders={ds})"
                        )
                        continue
                    school = (k.get('inferred_school') or '').strip()
                    new_names.append({
                        'name': name,
                        'kid': school if school else '',
                        'kind': 'person',
                    })
                parsed_data['new_names'] = new_names[:4]
            except Exception as e:
                print(f"[Digest] Warning: could not build new_names list: {e}")
                parsed_data['new_names'] = []

        # Account-deletion guard: a parse + extraction can take 60+ seconds.
        # If the customer hit "delete account" mid-flight, their user row
        # is gone but the digest is about to fire to the now-orphaned email.
        # Re-check the user exists right before send and bail if not.
        latest_user = db.get_user(user_id)
        if not latest_user:
            print(f"[Digest] User {user_id} no longer exists; aborting send (account deletion race)")
            if job_id:
                try:
                    db.complete_digest_job(job_id, status='cancelled',
                                           error='user deleted during digest')
                except Exception:
                    pass
            return parsed_data

        # A3 — pre-send distribution sanity check. Defense in depth
        # against the Heather-class bug where the parser's tiebreaker
        # would attribute school-wide items to one kid in a 2+ kid
        # household. Flips school-wide titles to Family when the
        # distribution looks lopsided. Fail-open.
        parsed_data = _pre_send_sanity_check(parsed_data, db, user_id)

        # A whole-school date at a school 2+ registered kids attend never
        # carries one kid's name. The sanity check above only looks when one
        # kid holds >=95% of the letter, which a two-kid household with a busy
        # week never trips. Relabel only, fail-open.
        try:
            from attribution_rules import apply_shared_school_floor
            _floor_moved = apply_shared_school_floor(
                parsed_data, db.get_user_children(user_id) or [])
            if _floor_moved:
                print(f"[shared-school-floor] uid={user_id} moved "
                      f"{_floor_moved} row(s) to Family")
        except Exception as _floor_err:
            print(f"[shared-school-floor] skipped (non-fatal): {_floor_err}")

        # ── Canonical assembly (founder-gated): the SINGLE path that resolves
        # the "one real thing across three sources" problem. On the UNIFIED set
        # (this-run parse + DB-resurfaced Coming Up + schedule-changes) it:
        #   1. filters grade-mismatches once (subsumes the parse-time guard's
        #      blind spot on resurfaced items),
        #   2. groups every facet of one thing — its event + to-dos + bring +
        #      schedule-change + re-sends — into ONE canonical item and collapses
        #      it to a single row,
        #   3. suppresses a thing if ANY of its facets was dismissed, so dismiss
        #      sticks across event/action/kid/title drift,
        #   4. ladders every source email about the thing onto the survivor so
        #      the "why" pass can draw on the origin + best email.
        # Fully gated + fail-open: a non-allowlisted user or any error leaves
        # parsed_data byte-identical to today.
        try:
            if (CANONICAL_FIXES_ALL_USERS
                    or (user.get('email') or '').strip().lower() in CANONICAL_FIXES_ALLOWLIST):
                from canonical_assembly import (build_canonical_bundles,
                                                apply_canonical_collapse)
                _children = db.get_user_children(user_id)
                _reg_kids = {(c.get('name') or '').strip().lower()
                             for c in _children if c.get('name')}
                _reg_grades = []
                _kid_grades = {}  # name -> grade, for school-aware per-kid matching
                for _c in _children:
                    _g = (_c.get('current_grade') or '').strip()
                    if not _g and _c.get('grade') not in (None, ''):
                        _g = str(_c.get('grade')).strip()
                    if _g:
                        _reg_grades.append(_g)
                        _nm = (_c.get('name') or '').strip()
                        if _nm:
                            _kid_grades[_nm] = _g
                # A grade-less kid used to be absent from this map entirely, so
                # the named-kid fail-open couldn't see her and her rows were
                # judged against a sibling's grade. Keep-only, flagged.
                from grade_utils import include_gradeless_kid_names
                include_gradeless_kid_names(_kid_grades, _children)

                # Imminence override REMOVED 2026-05-31. It used to resurface a
                # dismissed milestone/registered-activity that was coming up — but
                # that OVERRIDES the user's explicit choice. Dismiss must mean
                # dismiss: it's the contract the dismiss-stick work exists to
                # protect, and auto-resurfacing is the exact "dismissed things
                # reappear" behavior we killed. The right remedy for an ACCIDENTAL
                # dismiss is a user-controlled UNDO / restore, NOT the system
                # second-guessing the parent. (should_resurface_dismissed and
                # get_imminent_dismissed_events remain defined but unused; cleanup
                # + the restore affordance are tracked for the redesign.)

                # Durable dismiss titles + the per-item dismiss test. Loaded
                # FIRST so the dismiss can run as its OWN independently-wrapped
                # pass BEFORE the grade guard / collapse. ROOT CAUSE of the
                # 2026-05-30 re-worded-survey leak: dismiss-stick used to run
                # only INSIDE build_canonical_bundles, so when an earlier step
                # (grade guard / bundling) threw, the whole block fell through
                # fail-open and the dismissed survey re-rendered. Decoupling +
                # per-step wrapping below means a failure in any one step can no
                # longer silently skip suppression. (Engineering review
                # 2026-05-30 — fragility fix, not a patch.)
                from canonical_assembly import matches_dismissed_scoped
                _dismissed_items = []
                _dismiss_registered = []
                try:
                    _dismissed_items = db.get_dismissed_items(user_id)
                    _dismiss_registered = db.get_user_children(user_id) or []
                except Exception as _e:
                    print(f"[canonical] dismissed-items load skipped: {_e}")
                print(f"[canonical] dismissed_items_loaded="
                      f"{len(_dismissed_items)} for {user.get('email')}")

                def _canon_dismissed(item):
                    # An intentionally-resurfaced imminent milestone/activity is
                    # NOT treated as dismissed (else we'd re-bury the recital we
                    # just un-hid). Checked FIRST so the override also wins over
                    # the durable-topic match below.
                    if item.get('_resurface_override'):
                        return False
                    eid = item.get('event_id') or ''
                    aid = item.get('_action_id') or item.get('item_id') or ''
                    try:
                        if eid and db.is_event_dismissed(eid):
                            return True
                    except Exception:
                        pass
                    try:
                        if aid and db.is_action_dismissed(aid):
                            return True
                    except Exception:
                        pass
                    # Durable "dismiss the recurring thing": the per-id checks
                    # miss a re-worded weekly re-send (new id). If this item's
                    # topic core EXACTLY matches something the user dismissed,
                    # it's the same recurring thing -> keep it dismissed.
                    try:
                        _t = (item.get('title') or item.get('task')
                              or item.get('item') or item.get('change') or '')
                        _kind = 'action' if (item.get('task') or item.get('item')) else 'event'
                        if matches_dismissed_scoped(_t, item.get('child'), _kind,
                                                    _dismissed_items, _dismiss_registered):
                            return True
                    except Exception:
                        pass
                    return False

                # (A) STANDALONE dismiss pass — robust + independent of the
                # collapse/grade steps below. Removes every dismissed item
                # (per-id OR re-worded-topic) directly from the render lists and
                # records its persisted id for the TODAY SAFETY NET. Never
                # touches a _resurface_override row. This is the suppression that
                # MUST hold; collapse below is a best-effort nicety on top.
                _predropped_event_ids = set()
                _predropped_action_ids = set()
                try:
                    _dismiss_removed = 0
                    for _key, _is_event in (('events', True), ('coming_up', True),
                                            ('schedule_changes', True),
                                            ('action_items', False),
                                            ('items_to_bring', False)):
                        _lst = parsed_data.get(_key)
                        if not isinstance(_lst, list) or not _lst:
                            continue
                        _keep = []
                        for _it in _lst:
                            if isinstance(_it, dict) and _canon_dismissed(_it):
                                _pid = (_it.get('event_id') or _it.get('_action_id')
                                        or _it.get('item_id') or '')
                                if _pid:
                                    (_predropped_event_ids if _is_event
                                     else _predropped_action_ids).add(str(_pid))
                                _dismiss_removed += 1
                                continue
                            _keep.append(_it)
                        parsed_data[_key] = _keep
                    if _dismiss_removed:
                        print(f"[canonical] dismiss pass removed {_dismiss_removed} "
                              f"dismissed item(s) for {user.get('email')}")
                except Exception as _e:
                    print(f"[canonical] dismiss pass skipped (non-fatal): {_e}")

                # (A2) CONTENT-FOLLOWING born-hide (durable-judgment Part B).
                # If the judge hid a topic before, a fresh re-send / sibling of
                # the SAME topic is born hidden (recoverable, reason
                # 'judge_relevance:topic_rematch') so the parent stops seeing the
                # weekly Zimriyah/Alumni/Performances copies they never want.
                # Founder-first + fully fail-open (any error leaves items shown).
                # Hard red-team guards, all mandatory:
                #   F1 — NEVER hide a row whose child_name resolves to ANY
                #        registered kid (attribution-based, incl. comma-multi).
                #   F2 — STRICT kid-scope match (a shared hidden topic never
                #        buries a kid candidate; handled in the matcher).
                #   F3 — never cross kind (event-hide never buries an action).
                #   F9 — never re-bury a topic the parent explicitly recovered.
                try:
                    import judge_sweep as _js_bh
                    if _js_bh.sweep_enabled(user_email):
                        from canonical_assembly import (
                            _topic_core as _tc,
                            matches_hidden_topic_strict as _match_hidden)
                        _hidden_topics = db.get_hidden_topics(user_id, days=30)
                        _bh_children = _dismiss_registered or (
                            db.get_user_children(user_id) or [])
                        _recovered_cores = []
                        for _rt in (db.get_user_unhidden_topics(user_id) or []):
                            _rc = _tc(_rt.get('title') or '')
                            if len(_rc) >= 2:
                                _recovered_cores.append(frozenset(_rc))
                        _bh_hidden = 0
                        if _hidden_topics:
                            for _key, _is_event in (('events', True),
                                                    ('coming_up', True),
                                                    ('schedule_changes', True),
                                                    ('action_items', False),
                                                    ('items_to_bring', False)):
                                _lst = parsed_data.get(_key)
                                if not isinstance(_lst, list) or not _lst:
                                    continue
                                _keep = []
                                for _it in _lst:
                                    _hit = False
                                    try:
                                        if isinstance(_it, dict) and not _it.get('_resurface_override'):
                                            _t = (_it.get('title') or _it.get('task')
                                                  or _it.get('item') or _it.get('change') or '')
                                            _kind = ('action' if (_it.get('task') or _it.get('item'))
                                                     else 'event')
                                            _kid = _it.get('child') or _it.get('child_name')
                                            # F1: a registered kid is never born-hidden.
                                            _reg = _js_bh._child_resolves_registered(_kid, _bh_children)
                                            # F9: never re-bury a recovered topic.
                                            _rec = frozenset(_tc(_t)) in _recovered_cores
                                            if (not _reg) and (not _rec) and _match_hidden(
                                                    _t, _kid, _kind, _hidden_topics, _bh_children):
                                                _hit = True
                                    except Exception:
                                        _hit = False
                                    if _hit:
                                        _pid = (_it.get('event_id') or _it.get('_action_id')
                                                or _it.get('item_id') or '')
                                        if _pid:
                                            try:
                                                if _is_event:
                                                    db.mark_event_hidden(user_id, _pid,
                                                                         'judge_relevance:topic_rematch')
                                                    _predropped_event_ids.add(str(_pid))
                                                else:
                                                    db.mark_action_hidden(user_id, _pid,
                                                                          'judge_relevance:topic_rematch')
                                                    _predropped_action_ids.add(str(_pid))
                                            except Exception as _mhe:
                                                print(f"[topic-rematch] mark_hidden "
                                                      f"failed {_pid}: {_mhe}")
                                        _bh_hidden += 1
                                        continue
                                    _keep.append(_it)
                                parsed_data[_key] = _keep
                        if _bh_hidden:
                            print(f"[topic-rematch] born-hid {_bh_hidden} item(s) "
                                  f"for {user.get('email')} (recoverable)")
                except Exception as _bhe:
                    print(f"[topic-rematch] pass skipped (non-fatal): {_bhe}")

                # (B) Grade-mismatch guard on the UNIFIED set — the parse-time
                # guard only saw this-run items; this catches the resurfaced
                # Coming Up + any action/bring, in one place. HARD-DROPS a
                # grade-mismatched item (discards the guard's `filtered` return)
                # — a wrong-grade item reaching the wrong parent is the bug.
                # Wrapped so a guard failure can't cascade past dismiss above.
                # NOTE: grade-mismatch drops are intentionally DISCARDED for this
                # render only (not persisted hidden). Persisting them made a
                # false-positive permanent and un-recoverable when a parent later
                # corrected a kid's grade; the render-only discard is re-evaluated
                # every send, so it self-heals. Area 1's named-kid fail-open
                # already prevents the common false drops that fed this.
                try:
                    if _reg_grades:
                        from grade_utils import (apply_grade_mismatch_guard,
                                                 stale_unconfirmed_kid_names)
                        # Kids whose stored grade predates this school year and
                        # whom the parent hasn't confirmed for it. Honored only
                        # under GRADE_STALENESS_ABSTAIN; keep-only when it is.
                        _stale_kids = stale_unconfirmed_kid_names(_children)
                        for _key, _kind in (('events', 'event'), ('coming_up', 'event'),
                                            ('action_items', 'action'),
                                            ('items_to_bring', 'action')):
                            _lst = parsed_data.get(_key)
                            if isinstance(_lst, list) and _lst:
                                _kept, _ = apply_grade_mismatch_guard(
                                    _lst, _reg_grades, item_kind=_kind,
                                    kid_grades=_kid_grades,
                                    stale_grade_kids=_stale_kids)
                                parsed_data[_key] = _kept
                except Exception as _e:
                    print(f"[canonical] grade guard skipped (non-fatal): {_e}")

                # (B2) Out-of-season guard on the unified set. Catches events
                # ALREADY persisted with a wrong-month date (a fixed-season
                # holiday/break stamped into the wrong month by a flattened
                # newsletter calendar) so they drop from the render even
                # without a fresh scan. HARD-DROP — a Presidents'-Day-in-June
                # row is a date error, not a real event.
                try:
                    from date_sanity import apply_out_of_season_guard
                    for _key in ('events', 'coming_up'):
                        _lst = parsed_data.get(_key)
                        if isinstance(_lst, list) and _lst:
                            _kept, _ = apply_out_of_season_guard(
                                _lst, date_field='date', item_kind='event')
                            parsed_data[_key] = _kept
                except Exception as _e:
                    print(f"[canonical] out-of-season guard skipped (non-fatal): {_e}")

                # (B2.5) Re-normalize activity_type on the unified set (Area 1,
                # 2026-06-04). Resurfaced coming_up rows persisted with a stale
                # ambiguous tag ('other'/'admin') would hit the B3 vague-fragment
                # LLM and be dropped; upgrade terse camp/religious milestones to
                # their kid category here too (fresh parses are handled in the
                # parser at 6c.5). Never overrides a confident tag; skips promos.
                try:
                    from activity_normalize import normalize_activity_type
                    for _key, _tf in (('events', 'title'), ('coming_up', 'title'),
                                      ('action_items', 'task'), ('items_to_bring', 'item')):
                        _lst = parsed_data.get(_key)
                        if isinstance(_lst, list):
                            for _it in _lst:
                                if isinstance(_it, dict):
                                    _txt = (_it.get(_tf) or _it.get('title')
                                            or _it.get('task') or _it.get('item') or '')
                                    _it['activity_type'] = normalize_activity_type(
                                        _txt, _it.get('activity_type'))
                except Exception as _e:
                    print(f"[canonical] activity_type re-normalize skipped (non-fatal): {_e}")

                # (B2.9) Date reconcile — "freshest source wins". When the same
                # event is persisted twice with DIFFERENT upcoming dates from
                # DIFFERENT source emails (blairfrosenberg's 'Water Day (Week 3)'
                # minted 7/16 from a stale season guide AND 7/15 from a fresh
                # camper-info email), the newest source wins and the staler-source
                # row is RECOVERABLY hidden (reason 'superseded_by_fresher').
                # Same-source multi-mints are only flagged, never auto-picked.
                # Default-OFF env flag DATE_RECONCILE, read at call time. Runs on
                # the persisted rows for THIS user only; hidden losers are also
                # dropped from this render's in-memory lists by event_id.
                try:
                    _dr_on = os.environ.get('DATE_RECONCILE', '').strip().lower() in ('1', 'true', 'yes', 'on')
                    if _dr_on:
                        from event_reconcile import reconcile_conflicting_dates
                        _dr = reconcile_conflicting_dates(db, user_id, execute=True)
                        _dr_hidden = set(_dr.get('hidden_event_ids') or [])
                        if _dr_hidden:
                            for _key in ('events', 'coming_up'):
                                _lst = parsed_data.get(_key)
                                if isinstance(_lst, list) and _lst:
                                    parsed_data[_key] = [
                                        _it for _it in _lst
                                        if not (isinstance(_it, dict)
                                                and _it.get('event_id') in _dr_hidden)]
                            print(f"[canonical] date-reconcile hid {len(_dr_hidden)} "
                                  f"superseded row(s) for {user.get('email')}")
                except Exception as _e:
                    print(f"[canonical] date-reconcile skipped (non-fatal): {_e}")

                # (B3) Family-noise guard — cut the parent's-own-life /
                # cultural-institution / promo rows that land as "Family" (no
                # kid) and bloat busy inboxes past Gmail's clip. Hard-keep
                # fences protect kid rows; is_marketing_sender is a deterministic
                # drop; the ambiguous residue gets an LLM keep/drop call
                # (bias-keep). Dropped rows are MARKED HIDDEN (reason
                # 'family_noise', NOT 'marketing_sender') so they're recoverable
                # in the "We hid the following items" footer, and removed from
                # this render. Already-hidden rows are skipped so the LLM never
                # re-classifies a decided row; a row with no persisted id is
                # KEPT (can't be made recoverable, so never silently dropped).
                # Two env kill-switches read at call time: FAMILY_NOISE_FILTER
                # (whole step) and FAMILY_NOISE_LLM (the model call only).
                # Plus NOISE_GUARD_EVENTS_EXEMPT (default OFF), which narrows
                # the admission list to actions only — see
                # family_filters.noise_guard_lists.
                try:
                    # Both gates now live in family_filters (one home), so
                    # /admin/flags resolves them by CALLING the real gate
                    # rather than modelling it. Parse is unchanged.
                    from family_filters import (family_noise_filter_enabled,
                                                family_noise_llm_enabled)
                    _fn_on = family_noise_filter_enabled()
                    if _fn_on:
                        _fn_llm = family_noise_llm_enabled()
                        from family_filters import (apply_family_noise_guard,
                                                    noise_guard_lists)
                        try:
                            _fn_kids = db.get_user_children(user_id) or []
                        except Exception:
                            _fn_kids = []
                        # Admission list lives in family_filters (one list, one
                        # home) and honors NOISE_GUARD_EVENTS_EXEMPT, default
                        # OFF: ON removes events from this guard entirely.
                        for _key, _kind, _is_event in noise_guard_lists():
                            _lst = parsed_data.get(_key)
                            if isinstance(_lst, list) and _lst:
                                _kept, _noise = apply_family_noise_guard(
                                    _lst, item_kind=_kind, use_llm=_fn_llm,
                                    children=_fn_kids)
                                _hid = 0
                                for _it in _noise:
                                    _pid = (_it.get('event_id') or _it.get('_action_id')
                                            or _it.get('item_id') or '')
                                    if not _pid:
                                        _kept.append(_it)  # can't make recoverable → keep, never silently drop
                                        continue
                                    try:
                                        if _is_event:
                                            db.mark_event_hidden(user_id, _pid, 'family_noise')
                                        else:
                                            db.mark_action_hidden(user_id, _pid, 'family_noise')
                                        _hid += 1
                                        # Measurement (2026-08-02): which PATH produced
                                        # this drop — the deterministic cascade or the
                                        # residue LLM. Both write the same
                                        # hidden_reason 'family_noise' (matched EXACTLY
                                        # at database._reason_is_floored, so a
                                        # sub-reason would break that check), which left
                                        # the FAMILY_NOISE_SUBJECT_RULE blast radius
                                        # unsizeable. Fail-soft; never affects the send.
                                        try:
                                            db.log_quality_event(
                                                user_id=user_id,
                                                user_email=user.get('email'),
                                                kind='family_noise_path',
                                                detail=(_it.get('_family_noise_path')
                                                        or 'unknown'))
                                        except Exception:
                                            pass
                                    except Exception as _mh:
                                        _kept.append(_it)  # mark failed → keep so nothing is lost
                                        print(f"[canonical] family-noise mark_hidden failed for {_pid}: {_mh}")
                                parsed_data[_key] = _kept
                                if _hid:
                                    print(f"[canonical] family-noise hid {_hid} {_key} "
                                          f"row(s) for {user.get('email')}")
                except Exception as _e:
                    print(f"[canonical] family-noise guard skipped (non-fatal): {_e}")

                # (B3.2) Legal/ToS-boilerplate guard (2026-06-12, jpkafenbaum
                # SchoolDoc defect): a vendor's terms-of-service clauses stored
                # as kid to-dos/events ("opt out of the arbitration agreement",
                # "abide by all copyright notices, trademark rules...") never
                # render as parental tasks. Deterministic only (no LLM), applies
                # regardless of kid attribution (the SchoolDoc clauses were
                # kid-attributed). Dropped rows are MARKED HIDDEN with reason
                # 'legal_boilerplate' so they stay recoverable in the Hidden
                # footer; a row with no persisted id is KEPT (never silently
                # dropped). The durable read-filters in get_open_action_items /
                # get_week_ahead_events already stop them rendering — this pass
                # makes the hide durable + auditable on the stored row.
                try:
                    from family_filters import apply_legal_boilerplate_guard
                    for _key, _kind, _is_event in (
                        ('events', 'event', True), ('coming_up', 'event', True),
                        ('action_items', 'action', False),
                        ('items_to_bring', 'action', False),
                    ):
                        _lst = parsed_data.get(_key)
                        if not (isinstance(_lst, list) and _lst):
                            continue
                        _kept, _legal = apply_legal_boilerplate_guard(
                            _lst, item_kind=_kind)
                        if not _legal:
                            continue
                        _hid = 0
                        for _it in _legal:
                            _pid = (_it.get('event_id') or _it.get('_action_id')
                                    or _it.get('item_id') or '')
                            if not _pid:
                                _kept.append(_it)  # can't make recoverable → keep
                                continue
                            try:
                                if _is_event:
                                    _ok = db.mark_event_hidden(
                                        user_id, _pid, 'legal_boilerplate')
                                else:
                                    _ok = db.mark_action_hidden(
                                        user_id, _pid, 'legal_boilerplate')
                                if _ok:
                                    _hid += 1
                                else:
                                    _kept.append(_it)  # user recovered it → honor that
                            except Exception as _mh:
                                _kept.append(_it)  # mark failed → keep, never lose
                                print(f"[canonical] legal-boilerplate mark_hidden "
                                      f"failed for {_pid}: {_mh}")
                        parsed_data[_key] = _kept
                        if _hid:
                            print(f"[canonical] legal-boilerplate hid {_hid} {_key} "
                                  f"row(s) for {user.get('email')}")
                except Exception as _e:
                    print(f"[canonical] legal-boilerplate guard skipped (non-fatal): {_e}")

                # (B3.3) Content-level marketing/promo guard (2026-06-21). The
                # gap the sender denylists missed: an Artkive photo-print PROMO
                # became a digest's subject + headline because a promo is a
                # promo regardless of its sending DOMAIN. is_promotional_content
                # judges the extracted ITEM's title+description directly (high-
                # precision: one strong promo signal or >= 2 distinct weak ones),
                # with a .edu/.org school-sender exemption so a legit Book Fair /
                # Spirit Wear order is never touched. Applies regardless of kid
                # attribution (Artkive rode in kid-attributed). Dropped rows are
                # MARKED HIDDEN with reason 'marketing_content' so they stay
                # RECOVERABLE in the Hidden footer (one-tap recover); a row with
                # no persisted id is KEPT (never silently dropped). Env kill
                # switch MARKETING_CONTENT_GUARD (default ON), read at call time.
                try:
                    _mc_on = os.environ.get(
                        'MARKETING_CONTENT_GUARD', '1').strip().lower() in (
                        '1', 'true', 'yes', 'on')
                    if _mc_on:
                        from family_filters import apply_marketing_content_guard
                        # The family's registered school context exempts legit
                        # school commerce (book fair, spirit wear) even from a
                        # .com school sender (founder fix 2026-06-22 — TLD check
                        # missed most schools). School NAMES from the kids'
                        # profiles + the user's watched senders.
                        _school_names, _school_senders = [], []
                        try:
                            for _c in (db.get_user_children(user_id) or []):
                                _sn = (_c.get('school') or '').strip()
                                if _sn:
                                    _school_names.append(_sn)
                            for _ws in (db.get_user_watched_senders(user_id) or []):
                                _sp = (_ws.get('sender_pattern') or '').strip()
                                if _sp:
                                    _school_senders.append(_sp)
                        except Exception:
                            pass
                        for _key, _kind, _is_event in (
                            ('events', 'event', True), ('coming_up', 'event', True),
                            ('action_items', 'action', False),
                            ('items_to_bring', 'action', False),
                        ):
                            _lst = parsed_data.get(_key)
                            if not (isinstance(_lst, list) and _lst):
                                continue
                            _kept, _promo = apply_marketing_content_guard(
                                _lst, item_kind=_kind,
                                school_senders=_school_senders,
                                school_names=_school_names)
                            if not _promo:
                                continue
                            _hid = 0
                            for _it in _promo:
                                _pid = (_it.get('event_id') or _it.get('_action_id')
                                        or _it.get('item_id') or '')
                                if not _pid:
                                    _kept.append(_it)  # can't make recoverable → keep
                                    continue
                                try:
                                    if _is_event:
                                        _ok = db.mark_event_hidden(
                                            user_id, _pid, 'marketing_content')
                                    else:
                                        _ok = db.mark_action_hidden(
                                            user_id, _pid, 'marketing_content')
                                    if _ok:
                                        _hid += 1
                                    else:
                                        _kept.append(_it)  # user recovered it → honor that
                                except Exception as _mh:
                                    _kept.append(_it)  # mark failed → keep, never lose
                                    print(f"[canonical] marketing-content mark_hidden "
                                          f"failed for {_pid}: {_mh}")
                            parsed_data[_key] = _kept
                            if _hid:
                                print(f"[canonical] marketing-content hid {_hid} {_key} "
                                      f"row(s) for {user.get('email')}")
                except Exception as _e:
                    print(f"[canonical] marketing-content guard skipped (non-fatal): {_e}")

                # JUDGE CONSUMER (build-team spec JUDGE_SHIP_READINESS_2026-06-24).
                # The single safe place that turns judge verdicts into render
                # actions: relevance 'drop' -> recoverable Hidden footer (never
                # delete); fail-open; only relevance=='drop' hides (self_sufficient
                # is NOT a drop signal); over-blank guard keeps a confident prior
                # kid. Gated JUDGE_RENDER_ENABLED (default OFF) + JUDGE_RENDER_SHADOW
                # (default ON = log-only). No-op + zero cost when disabled. Fully
                # fail-open — never raises into the pipeline.
                try:
                    import judge_consumer as _jc
                    _jc_summary = _jc.maybe_run_consumer(
                        db, user_id, parsed_data, user_email=user.get('email'))
                    # RENDER/HIDE RECONCILE (JUDGE_RENDER_RECONCILE, default OFF).
                    # Prod forensics (allisonrothbart Jul 7): a judge-dropped event
                    # was removed from the in-memory parsed_data by the consumer AND
                    # persisted hidden in the DB, yet still shipped in the rendered
                    # HTML — the today-safety-net re-queried pending_events for today
                    # and re-injected the hidden row, because its DB-side hide
                    # predicate lives behind the SEPARATE HIDE_AUTHORITY_ENABLED flag
                    # and the judge-dropped id was in NONE of the dropped-sets the
                    # safety net + assembly-contract consult. Fix the CLASS: fold the
                    # consumer's applied drops into _predropped_*_ids, which flow into
                    # _canonical_dropped_*_ids (main.py:~3364) — the exact keys the
                    # safety-net skip-gate (digest_sender ~11250) and assembly
                    # contract (~5443) already honor. Deterministic, cheap, no new
                    # keying. OFF = byte-identical. Fail-open: any error leaves the
                    # dropped-set as-is (the consumer's in-memory removal still held).
                    if _jc_summary and _jc.render_reconcile_enabled():
                        _rc_ev = {str(x) for x
                                  in (_jc_summary.get('dropped_event_ids') or []) if x}
                        _rc_ac = {str(x) for x
                                  in (_jc_summary.get('dropped_action_ids') or []) if x}
                        if _rc_ev:
                            _predropped_event_ids |= _rc_ev
                        if _rc_ac:
                            _predropped_action_ids |= _rc_ac
                        if _rc_ev or _rc_ac:
                            print(f"[judge-consumer] RECONCILE folded "
                                  f"{len(_rc_ev)} event + {len(_rc_ac)} action "
                                  f"judge-drop(s) into the dropped-set for "
                                  f"{user.get('email')}")
                except Exception as _jce:
                    print(f"[judge-consumer] hook skipped (non-fatal): {_jce}")

                # (B4) Membership-org content filter — SHADOW-FIRST. Affiliation
                # orgs (JCC, synagogue, school education foundation, Girl Scouts
                # council) mix GENERAL marketing (galas, council news, fundraisers,
                # public celebrations) with REAL child logistics (troop meetings,
                # enrolled camp/class sessions, ceremonies). A sender block would
                # eat the real kid mail, so we judge PER EVENT: drop only the rows
                # with NO child-specific hook, RECOVERABLY (reason 'family_noise' →
                # the same Hidden footer). live_enabled defaults OFF → log-only.
                # Deliberately conservative: a digest-dropping filter (semantic
                # reconcile) ate real kid events on 2026-06-07; prove this shadow
                # on real data before enforcing. Founder allowlist only. Fail-open.
                try:
                    import membership_org_filter as _mof
                    _muser = (user.get('email') or '')
                    if _mof.shadow_enabled(_muser):
                        _mlive = _mof.live_enabled(_muser)
                        try:
                            _mkids = [c.get('name') for c in
                                      (db.get_user_children(user_id) or []) if c.get('name')]
                        except Exception:
                            _mkids = []
                        for _mkey, _m_is_event in (
                            ('events', True), ('coming_up', True),
                            ('action_items', False), ('items_to_bring', False),
                        ):
                            _mlst = parsed_data.get(_mkey)
                            if not (isinstance(_mlst, list) and _mlst):
                                continue
                            _mkept, _mdrop = _mof.evaluate(_mlst, _mkids)
                            if not _mdrop:
                                continue
                            _mt = '; '.join(
                                (str(x.get('title') or x.get('task') or x.get('item') or '')[:50]
                                 + f" [{x.get('child') or x.get('child_name') or 'Family'}]")
                                for x in _mdrop)
                            print(f"[membership-org] {'HIDE' if _mlive else 'SHADOW'} "
                                  f"{len(_mdrop)} {_mkey} for {_muser}: {_mt}")
                            if not _mlive:
                                continue  # shadow: log only, drop nothing
                            for _mit in _mdrop:
                                _mpid = (_mit.get('event_id') or _mit.get('_action_id')
                                         or _mit.get('item_id') or '')
                                if not _mpid:
                                    _mkept.append(_mit)  # no id → can't recover → keep
                                    continue
                                try:
                                    if _m_is_event:
                                        _ok = db.mark_event_hidden(user_id, _mpid, 'family_noise')
                                    else:
                                        _ok = db.mark_action_hidden(user_id, _mpid, 'family_noise')
                                    # A False return (no row hidden — stale id, or a
                                    # row the parent already RECOVERED via the footer)
                                    # means we can't make it recoverable → keep it,
                                    # never drop it from the render with no footer trail.
                                    if not _ok:
                                        _mkept.append(_mit)
                                except Exception as _mh:
                                    _mkept.append(_mit)  # mark failed → keep, never lose
                                    print(f"[membership-org] mark_hidden failed {_mpid}: {_mh}")
                            parsed_data[_mkey] = _mkept
                except Exception as _e:
                    print(f"[membership-org] filter skipped (non-fatal): {_e}")

                # (B4.6) Adult civic / electoral content (civic_content.py).
                # A town newsletter minted "submit candidate nomination
                # paperwork before the extended deadline" as a dated personal
                # to-do on a customer's account (2026-08-11), and the SMS layer
                # texted it to her as due tomorrow. Nobody in that household is
                # running for office. Same recoverable shape as B4 above
                # (reason 'adult_civic' → Hidden footer, one tap back), same
                # shadow-first discipline: CIVIC_CONTENT_FILTER defaults OFF,
                # so until it is flipped this logs what it WOULD hide and hides
                # nothing. Fail-open: any error leaves parsed_data as-is.
                try:
                    import civic_content as _cc
                    _clive = _cc.filter_enabled()
                    try:
                        _ckids = [c.get('name') for c in
                                  (db.get_user_children(user_id) or []) if c.get('name')]
                    except Exception:
                        _ckids = []
                    for _ckey, _c_is_event in (
                        ('events', True), ('coming_up', True),
                        ('action_items', False), ('items_to_bring', False),
                    ):
                        _clst = parsed_data.get(_ckey)
                        if not (isinstance(_clst, list) and _clst):
                            continue
                        _ckept, _cdrop = _cc.evaluate(_clst, _ckids)
                        if not _cdrop:
                            continue
                        _ct = '; '.join(
                            str(x.get('title') or x.get('task') or x.get('item') or '')[:60]
                            for x in _cdrop)
                        print(f"[civic-content] {'HIDE' if _clive else 'SHADOW'} "
                              f"{len(_cdrop)} {_ckey} for {user.get('email')}: {_ct}")
                        if not _clive:
                            continue  # shadow: log only, drop nothing
                        for _cit in _cdrop:
                            _cpid = (_cit.get('event_id') or _cit.get('_action_id')
                                     or _cit.get('item_id') or '')
                            if not _cpid:
                                _ckept.append(_cit)  # no id → can't recover → keep
                                continue
                            try:
                                _cok = (db.mark_event_hidden(user_id, _cpid, 'adult_civic')
                                        if _c_is_event
                                        else db.mark_action_hidden(user_id, _cpid, 'adult_civic'))
                                # False = stale id, or a row the parent already
                                # RECOVERED from the footer. Either way we can't
                                # make this recoverable, so we never drop it.
                                if not _cok:
                                    _ckept.append(_cit)
                            except Exception as _ch:
                                _ckept.append(_cit)  # mark failed → keep, never lose
                                print(f"[civic-content] mark_hidden failed {_cpid}: {_ch}")
                        parsed_data[_ckey] = _ckept
                except Exception as _e:
                    print(f"[civic-content] pass skipped (non-fatal): {_e}")

                # (B4.7) Provenance floor (provenance_floor.py) — the
                # deterministic no-AI "prove it belongs" check, born from the
                # 2026-08-12 Anthropic spend-cap brownout: with every model
                # call failing 400, the classifier failed open and junk (a
                # U-Haul quote, a newspaper salary article, a tech
                # newsletter, another app's "your daily digest has arrived")
                # shipped as kid events, some mis-attributed to real kids.
                # Every item must connect to a known child, school, camp,
                # activity/program/keyword, a watched sender, or content the
                # parent forwarded/texted; anything else is unproven. Same
                # recoverable shape as B4/B4.6 (reason 'unproven' -> Hidden
                # footer, one tap back), same shadow-first discipline:
                # PROVENANCE_FLOOR_ENABLED defaults OFF, so until flipped
                # this logs what it WOULD hide and hides nothing. The shadow
                # always runs (pure regex, cheap). Fail-open: any error
                # leaves parsed_data as-is.
                try:
                    import provenance_floor as _pfl
                    _pfl.apply_floor(db, user_id, user.get('email'),
                                     parsed_data,
                                     enforce=_pfl.floor_enabled())
                except Exception as _e:
                    print(f"[provenance-floor] pass skipped (non-fatal): {_e}")

                # (B4.8) Adult-content veto (founder directive 2026-08-14:
                # adult events, prescriptions and other non-kid content are
                # ALL out, even when mislabeled with a kid pill - the manual
                # QA found "Women's Singles Boot Camp" labeled with three
                # kids' names and an adult's antidepressant prescription with
                # dosage rendered as a to-do). High-precision shapes only
                # (family_filters._ADULT_LIFE_RES, corpus-verified against a
                # real-kid-title battery). Deliberately NO kid-label
                # override: mislabeling is exactly the failure this closes.
                # Same recoverable shape as B4/B4.6 (reason 'adult_content'
                # -> Hidden footer, one tap back). ADULT_CONTENT_VETO_ENABLED
                # read at call time; OFF = shadow log only. Fail-open.
                # Sunset: retire (make unconditional) once ON two clean weeks
                # with no adult-content row recovered from a Hidden footer.
                try:
                    import family_filters as _ffv
                    _av_on = (os.environ.get('ADULT_CONTENT_VETO_ENABLED')
                              or '').strip().lower() in ('1', 'true', 'yes', 'on')
                    for _avkey, _av_is_event in (
                        ('events', True), ('coming_up', True),
                        ('action_items', False), ('items_to_bring', False),
                    ):
                        _avlst = parsed_data.get(_avkey)
                        if not (isinstance(_avlst, list) and _avlst):
                            continue
                        _avkept, _avdrop = [], []
                        for _avit in _avlst:
                            _avtxt = ' '.join(str(_avit.get(k) or '') for k in
                                              ('title', 'task', 'item', 'description'))
                            (_avdrop if _ffv.is_adult_life_noise(_avtxt)
                             else _avkept).append(_avit)
                        if not _avdrop:
                            continue
                        _avt = '; '.join(
                            str(x.get('title') or x.get('task') or x.get('item') or '')[:50]
                            for x in _avdrop)
                        print(f"[adult-veto] {'HIDE' if _av_on else 'SHADOW'} "
                              f"{len(_avdrop)} {_avkey} for {user.get('email')}: {_avt}")
                        if not _av_on:
                            continue
                        for _avit in _avdrop:
                            _avid = (_avit.get('event_id') or _avit.get('_action_id')
                                     or _avit.get('item_id') or '')
                            if not _avid:
                                _avkept.append(_avit)
                                continue
                            try:
                                if _av_is_event:
                                    _avok = db.mark_event_hidden(user_id, _avid, 'adult_content')
                                else:
                                    _avok = db.mark_action_hidden(user_id, _avid, 'adult_content')
                                if not _avok:
                                    _avkept.append(_avit)
                            except Exception as _avh:
                                _avkept.append(_avit)
                                print(f"[adult-veto] mark_hidden failed {_avid}: {_avh}")
                        parsed_data[_avkey] = _avkept
                except Exception as _e:
                    print(f"[adult-veto] pass skipped (non-fatal): {_e}")

                # (B4.5) Camp week-authority contradiction guard (Aug 1 punch
                # list Fix 2, allisonrothbart). A camp-wide weekly newsletter
                # ("Week 6 Spirit Day") stamps its OWN season week-count onto
                # every family on its list, even one whose own registration-
                # confirmed first day is still ten days off. When a "First Day
                # of {camp}" anchor row is on file, any OTHER stored event about
                # that SAME camp dated BEFORE the anchor that asserts a camp-
                # wide week-number/in-session claim is unreliable for this
                # family specifically — hide it RECOVERABLY (reason
                # 'camp_week_mismatch') rather than let two flatly
                # contradictory camp-status claims both render. Default OFF
                # (CAMP_WEEK_AUTHORITY_GUARD_ENABLED), read at call time. Events
                # only (this is a camp SCHEDULE contradiction, not an action-
                # item concern). Fail-open: any error leaves parsed_data as-is.
                try:
                    import camp_week_authority as _cwa
                    if _cwa.enabled():
                        _cw_lists = ('events', 'coming_up')
                        _cw_by_id = {}
                        for _cwkey in _cw_lists:
                            for _it in (parsed_data.get(_cwkey) or []):
                                if isinstance(_it, dict) and _it.get('event_id'):
                                    _cw_by_id.setdefault(_it['event_id'], _it)
                        _cw_hits = _cwa.find_contradictions(list(_cw_by_id.values()))
                        if _cw_hits:
                            _cw_hide_ids = {h['event_id'] for h in _cw_hits if h.get('event_id')}
                            _cw_hid = 0
                            for _cwid in _cw_hide_ids:
                                try:
                                    if db.mark_event_hidden(user_id, _cwid, 'camp_week_mismatch'):
                                        _cw_hid += 1
                                except Exception as _cwh:
                                    print(f"[camp-week-authority] mark_hidden failed "
                                          f"for {_cwid}: {_cwh}")
                            if _cw_hid:
                                for _cwkey in _cw_lists:
                                    _cwlst = parsed_data.get(_cwkey)
                                    if isinstance(_cwlst, list) and _cwlst:
                                        parsed_data[_cwkey] = [
                                            _it for _it in _cwlst
                                            if not (isinstance(_it, dict)
                                                     and _it.get('event_id') in _cw_hide_ids)]
                                print(f"[camp-week-authority] hid {_cw_hid} "
                                      f"contradicting camp-week row(s) for "
                                      f"{user.get('email')}: {_cw_hits}")
                except Exception as _e:
                    print(f"[camp-week-authority] guard skipped (non-fatal): {_e}")

                # (C) Collapse duplicates + ladder source emails onto survivors
                # (so the "why" can draw on EVERY email about the thing). Dismiss
                # already applied in (A), so if this throws, suppression still
                # held. Wrapped independently.
                _dropped_event_ids = set(_predropped_event_ids)
                _dropped_action_ids = set(_predropped_action_ids)
                try:
                    _bundles = build_canonical_bundles(
                        parsed_data, registered_kids=_reg_kids,
                        dismissed_fn=_canon_dismissed)
                    _summary = apply_canonical_collapse(parsed_data, _bundles)
                    _dropped_event_ids |= set(_summary.get('dropped_event_ids', []))
                    _dropped_action_ids |= set(_summary.get('dropped_action_ids', []))
                    print(f"[canonical] collapsed={_summary['collapsed']} "
                          f"suppressed={_summary['suppressed']} "
                          f"removed={_summary['members_removed']} "
                          f"for {user.get('email')}")
                except Exception as _e:
                    print(f"[canonical] collapse skipped (non-fatal): {_e}")

                # Hand every removed persisted id (dismiss pass + collapse) to the
                # renderer so the TODAY SAFETY NET (which re-queries the DB for
                # today) does NOT re-inject and thereby un-collapse / un-dismiss
                # the very rows we removed.
                parsed_data['_canonical_dropped_event_ids'] = sorted(_dropped_event_ids)
                parsed_data['_canonical_dropped_action_ids'] = sorted(_dropped_action_ids)

                # (C.5) FINAL RENDER RECONCILE (JUDGE_RENDER_RECONCILE, default
                # OFF). Deterministic backstop that makes the render INPUT provably
                # hide-consistent: re-filter EVERY render list against the combined
                # dropped-id set (dismiss + judge-consumer + canonical collapse) so
                # a dropped id can never survive in ANY bucket the renderer reads —
                # not just today-dated (safety net) or contract-gated paths. Closes
                # the render/hide ordering leak at the source. Cheap set membership,
                # no new keying. OFF = byte-identical (the block is skipped whole).
                # Fail-open: any error leaves parsed_data as the passes left it.
                try:
                    import judge_consumer as _jc_rc
                    if _jc_rc.render_reconcile_enabled():
                        _rc_ev_all = set(_dropped_event_ids)
                        _rc_ac_all = set(_dropped_action_ids)
                        _rc_removed = 0
                        for _rckey, _rc_is_event in (
                                ('events', True), ('coming_up', True),
                                ('schedule_changes', True),
                                ('action_items', False), ('items_to_bring', False)):
                            _rclst = parsed_data.get(_rckey)
                            if not (isinstance(_rclst, list) and _rclst):
                                continue
                            _rckeep = []
                            _rcdrop = _rc_ev_all if _rc_is_event else _rc_ac_all
                            for _rcit in _rclst:
                                if not isinstance(_rcit, dict):
                                    _rckeep.append(_rcit)
                                    continue
                                _rcpid = str(
                                    _rcit.get('event_id') or _rcit.get('_action_id')
                                    or _rcit.get('item_id') or '')
                                if _rcpid and _rcpid in _rcdrop:
                                    _rc_removed += 1
                                    continue  # dropped upstream -> never render
                                _rckeep.append(_rcit)
                            parsed_data[_rckey] = _rckeep
                        if _rc_removed:
                            print(f"[judge-consumer] RECONCILE final pass removed "
                                  f"{_rc_removed} dropped row(s) from render lists "
                                  f"for {user.get('email')}")
                except Exception as _rce:
                    print(f"[judge-consumer] reconcile final pass skipped "
                          f"(non-fatal): {_rce}")

                # (D) Leak detector — if anything that SURVIVED still topic-
                # matches a dismissed title (and isn't an intentional resurface),
                # log it so the next real run names exactly what slipped. Under
                # the fix this should be silent; a LEAK-WARN line is the tripwire.
                try:
                    for _key in ('events', 'coming_up', 'action_items',
                                 'items_to_bring', 'schedule_changes'):
                        for _it in (parsed_data.get(_key) or []):
                            if (not isinstance(_it, dict)
                                    or _it.get('_resurface_override')):
                                continue
                            _t = (_it.get('title') or _it.get('task')
                                  or _it.get('item') or _it.get('change') or '')
                            _lk = 'action' if (_it.get('task') or _it.get('item')) else 'event'
                            if _t and matches_dismissed_scoped(_t, _it.get('child'), _lk,
                                                               _dismissed_items, _dismiss_registered):
                                print(f"[canonical] LEAK-WARN dismissed-topic "
                                      f"survived in {_key}: {_t!r} for "
                                      f"{user.get('email')}")
                except Exception:
                    pass
        except Exception as e:
            print(f"[canonical] assembly skipped (non-fatal): {e}")

        # Sender-cluster grouping RETIRED 2026-06-05 (founder: "No one will click
        # on [the See-all link], we need to retire it. If we need to clip, then we
        # should clip items based on how far out in time they are"). The pass used
        # to keep one survivor per >=4-event sender cluster and hide the rest behind
        # a "+N more like this -> See all" link. We now SHOW those events instead;
        # digest size is bounded by time-distance clipping (the caps + byte-cap in
        # the renderer, which trim the furthest-future items first), not by hiding a
        # run behind a dead link. The render-side "+N more like this" line is also
        # gone (digest_sender._v2_render_event_row).

        # Synthesis "why" pass — runs LAST (after every pass that can drop /
        # re-attribute / re-date / cluster an item), so it annotates the exact
        # rows that render. Annotate-only + fail-open: it never adds, removes,
        # re-dates, or re-attributes an item. Gated FAIL-CLOSED to
        # SYNTHESIS_ALLOWLIST while we validate. Pinned to current Sonnet.
        try:
            if emails and (user.get('email') or '').strip().lower() in SYNTHESIS_ALLOWLIST:
                parsed_data = parser.enrich_with_why(
                    parsed_data, emails, model='claude-sonnet-4-6')
                # NOTE: parse-time collapse (_collapse_duplicate_actions_into_events)
                # was rolled back 2026-05-30 — it only saw this-run items, so it
                # merged transportation but regressed the pajama party to 3 rows
                # (the duplicate spans a DB-resurfaced event + a schedule-change
                # it couldn't see). The correct fix is the render-time canonical
                # assembly layer (design workshop in progress). The function +
                # its tests are kept for that rebuild.
        except Exception as e:
            print(f"[Digest] synthesis pass error (non-fatal): {e}")

        # Send digest
        sender = DigestSender(gmail_client, base_url, db, user_id=user_id)
        # FIRST-LETTER FREEZE (2026-08-30): same stamp as the 2.0 site —
        # a freeze_build run parks its final bytes instead of sending.
        # Covers the dual-trial-kept-1.0 family. A freeze_build that cannot
        # park fails closed, because an hours-early build may never send now.
        try:
            import first_letter_freeze as _flf_mark
            _flf_mark.arm_sender_for_job(
                sender, db, user, job_id, automatic=False,
                trigger_source=_job_trigger_source)
        except Exception as _flf_err:
            error = str(_flf_err)
            try:
                db.complete_digest_job(
                    job_id, status='failed', error=error[:500])
            except Exception:
                pass
            print(f"[freeze] advance build refused: {_flf_err}")
            raise
        # OVERNIGHT HOLD (founder 2026-09-02): same rule as the 2.0 site —
        # an automatic send finishing between 9pm and 6am local parks for
        # 06:00. Never overrides a freeze park. Fail-open = sends now.
        try:
            import overnight_hold as _onh
            _onh.maybe_park(sender, db, user, job_id,
                            trigger_source=_job_trigger_source)
        except Exception as _onh_err:  # noqa: BLE001
            print(f"[overnight-hold] skipped (non-fatal): {_onh_err}")
        # FIRST-DIGEST COVERAGE GATE threading (founder directive 2026-08-03,
        # FIRST_DIGEST_COVERAGE_GATE_ENABLED, default OFF). Predicate
        # rescoped 2026-08-04 (first-touch redesign) — see
        # _first_send_gate_sentinel. Fail-open: any error leaves the
        # sentinel unset, which is the same as every other existing caller.
        try:
            _fd_sentinel = _first_send_gate_sentinel(db, user_id)
            if _fd_sentinel:
                sender._first_digest_gate_trigger_source = _fd_sentinel
        except Exception as _ts_err:
            print(f"[first-digest-gate] first-send lookup skipped "
                  f"(non-fatal): {_ts_err}")
        # A/B render variant ('prod' default = byte-identical to deployed).
        # 'new' renames the lower sections (This Week / Coming Up); 'old' is
        # the pre-overhaul baseline. Subject gets a matching label prefix.
        # FOUNDER 2026-07-12: the refined layout is the DAILY layout for the
        # pilot trio (digest_sender.NEW_LAYOUT_ALLOWLIST, DIGEST_NEW_LAYOUT
        # kill switch). Auto-resolve ONLY when the caller asked for the
        # default — an explicit admin &variant=... always wins. Auto-resolved
        # sends get NO subject prefix (that's a preview artifact).
        # Resolve via the single source of truth (digest_sender). An auto-resolve
        # (default 'prod' -> 'new' for a new-layout user) gets NO subject prefix;
        # an explicit &variant= that lands on 'new' still does. Compare against the
        # pre-resolve request to tell those two apart.
        _pre_resolve_variant = render_variant
        try:
            from digest_sender import resolve_render_variant as _resolve_variant
            render_variant = _resolve_variant(
                user_email,
                None if _pre_resolve_variant == 'prod' else _pre_resolve_variant)
        except Exception as _nl_e:
            print(f"[new-layout] resolve skipped (non-fatal): {_nl_e}")
        _auto_new_layout = (_pre_resolve_variant == 'prod'
                            and render_variant == 'new')
        sender._render_variant = render_variant
        sender._subject_prefix = '' if _auto_new_layout else {
            'new': 'NEW version · ',
            'old': 'Previous version · ',
        }.get(render_variant, '')
        # CHANGE 2b preview (UNKNOWN_PILLLESS_ENFORCED): admin preview can force
        # the finished blank-attribution rule ON for this single render without a
        # prod env-var flip (&force_unknown_pillless=1 on /admin/send-digest). The
        # resolver reads self._force_unknown_pillless; still a no-op unless
        # BLANK_ATTRIBUTION is also on. Default False = current behavior.
        sender._force_unknown_pillless = bool(force_unknown_pillless)
        # ENROLLMENT_PILL preview (&force_enrollment_pill=1 on /admin/send-digest):
        # name the kid from stored enrollment for this single render. Independent
        # of the flags above; default False = deployed behavior.
        sender._force_enrollment_pill = bool(force_enrollment_pill)
        # DIGEST_LAYOUT_REFRESH preview (&force_layout_refresh=1 on
        # /admin/send-digest): the refreshed layout in a real inbox before the
        # fleet flip. No-op on the prod/old variant (the refresh is chained to
        # the new variant). Default False = deployed behavior.
        sender._force_layout_refresh = bool(force_layout_refresh)
        # TODO_SURFACE preview: the render-side 'Ongoing' gate also honors the
        # force (main.py's durable re-load above already did).
        sender._force_todo_surface = bool(force_todo_surface)
        # Amendment C2 (per-inbox health disclosure): pass the household path's
        # unscanned-member list to the renderer. The render helper is itself
        # gated on INBOX_HEALTH_DISCLOSURE_ENABLED, so an empty/None list (every
        # per-user + solo caller) and a flag-OFF fleet both render nothing.
        sender._inbox_health_failures = _inbox_health_failures or []
        if subject_override:
            sender._subject_override = subject_override
        if force_saturday_recap:
            sender._v2_force_saturday = True
        # Make the TODAY SAFETY NET canonical-aware: it must not re-inject a
        # today row the canonical pass collapsed away or suppressed as dismissed.
        sender._v2_canonical_dropped_event_ids = set(
            parsed_data.get('_canonical_dropped_event_ids') or [])
        sender._v2_canonical_dropped_action_ids = set(
            parsed_data.get('_canonical_dropped_action_ids') or [])

        # POST-FILTER NARRATIVE GROUNDING (NARRATIVE_POST_FILTER_GROUNDING,
        # default OFF). The NON-empty sibling of QUIET_SUMMARY_COHERENCE. The AI
        # summary is written + grounding-checked at parse time, BEFORE the
        # digest-time hide guards (judge relevance, family-noise, marketing,
        # membership-org) run. On a day where the item the summary sold as the
        # highlight gets hidden, the intro pitches something the body no longer
        # contains (2026-07-11: jpkafenbaum's intro sold "Bug Safari Week ... on
        # Monday" while the judge had hidden that pending_events row after the
        # summary was grounded). Here, AFTER every hide has run and the survivor
        # lists are final, we re-check the summary against what actually shipped:
        # if any MULTI-word proper noun in the summary appears in a HIDDEN item's
        # title/task text but in NO surviving rendered item, clear the summary so
        # the renderer's deterministic (row-derived, grounded-by-construction)
        # fallback takes over. Items are never touched. OFF = byte-identical.
        # Fail-open everywhere: any exception leaves the summary as-is.
        try:
            import digest_sender as _pfg_ds
            _pfg_summary = (parsed_data.get('summary') or '').strip()
            if (_pfg_summary
                    and _pfg_ds._narrative_post_filter_grounding_enabled()):
                # Kid names + parent first name are excluded from the proper-noun
                # gate, mirroring the parse-time grounding guard in
                # digest_sender.py (~14701). A kid/parent name in the summary is
                # never an ungrounded-highlight signal.
                _pfg_exclude = []
                try:
                    for _c in (db.get_user_children(user_id) or []):
                        _nm = (_c.get('name') or '').strip()
                        if _nm:
                            _pfg_exclude.append(_nm)
                except Exception:
                    pass
                try:
                    _pfn = (user.get('display_name') or '').strip().split()
                    if _pfn:
                        _pfg_exclude.append(_pfn[0])
                except Exception:
                    pass
                # Survivor haystack: every rendered list the digest will show.
                _pfg_survivors = []
                for _sk in ('events', 'coming_up', 'schedule_changes',
                            'action_items', 'items_to_bring'):
                    for _si in (parsed_data.get(_sk) or []):
                        if not isinstance(_si, dict):
                            continue
                        for _f in ('title', 'task', 'item', 'change',
                                   'description'):
                            _v = _si.get(_f)
                            if isinstance(_v, str) and _v:
                                _pfg_survivors.append(_v)
                # Hidden haystack: everything hidden this cycle (judge,
                # family-noise, marketing, membership-org, legal). Reuse the
                # exact surface the recoverable Hidden footer reads (25h window),
                # so this covers every hide reason, not just the dropped-id sets.
                # marketing_sender EVENTS join this haystack only when
                # MARKETING_EVENTS_IN_HIDDEN_FOOTER is on; marketing actions
                # never do. Direction is conservative either way: a bigger
                # haystack can only CLEAR an ungrounded summary, never add one.
                _pfg_hidden_texts = []
                try:
                    from datetime import datetime as _pfg_dt, timedelta as _pfg_td
                    _pfg_since = (_pfg_dt.now() - _pfg_td(hours=25)).strftime(
                        '%Y-%m-%d %H:%M:%S')
                    _pfg_hidden = db.get_hidden_items_for_user_since(
                        user_id, _pfg_since) or {}
                    for _hi in (_pfg_hidden.get('events') or []):
                        _t = _hi.get('title') or _hi.get('description') or ''
                        if _t:
                            _pfg_hidden_texts.append(_t)
                    for _hi in (_pfg_hidden.get('actions') or []):
                        _t = _hi.get('task') or _hi.get('item') or ''
                        if _t:
                            _pfg_hidden_texts.append(_t)
                except Exception as _pfg_he:
                    print(f"[post-filter-grounding] hidden-item fetch "
                          f"skipped (non-fatal): {_pfg_he}")
                if _pfg_ds._post_filter_grounding_should_clear(
                        _pfg_summary, _pfg_survivors, _pfg_hidden_texts,
                        exclude=_pfg_exclude):
                    print(f"[post-filter-grounding] veto: a summary proper noun "
                          f"survives only in a hidden item; clearing summary "
                          f"for {user.get('email')}")
                    parsed_data['summary'] = ''
        except Exception as _pfg_e:
            print(f"[post-filter-grounding] guard skipped (non-fatal): {_pfg_e}")

        # FIRST-DIGEST AI REVIEW + AUTO-FIX, pre-render pass (founder
        # directive 2026-08-04, expanded same night: catch + FIX the
        # Morgan-class first-digest errors — marketing, adult events, dupes,
        # sibling mix-ups, wrong-kid labels — before the first email a new
        # customer ever sees). Runs ONLY when this send carries the
        # first-digest sentinel AND BOTH FIRST_DIGEST_AI_REVIEW_ENABLED and
        # FIRST_DIGEST_AI_AUTOFIX_ENABLED are on: one dry-run render, ONE
        # model call, recoverable fixes applied to the DB rows + parsed_data,
        # leftover findings stashed for the gate (which then makes NO second
        # call). The real generate_and_send below renders from the mutated
        # parsed_data — that IS the post-fix rerender. Review flag on with
        # autofix off = no pre-pass here; the gate does its own single
        # review call with zero mutations. Fully fail-open: any error leaves
        # parsed_data untouched and the send proceeds unchanged.
        # 2026-08-14: AI_REVIEW_ALL_DIGESTS_ENABLED (default OFF) widens the
        # SAME pass to every digest send — the two first-digest flags stay
        # prerequisites, so the predicate is (first-digest sentinel OR the
        # all-digests flag) AND review AND autofix. Off = byte-identical
        # first-digest-only behavior. One model call per send when on. The
        # predicate lives in digest_safety_gate.should_run_pre_render_review
        # so the gating logic is testable in one place.
        try:
            import digest_safety_gate as _fdai
            if _fdai.should_run_pre_render_review(
                    getattr(sender, '_first_digest_gate_trigger_source',
                            None)):
                _fdai.run_first_digest_review_with_autofix(
                    db, user_id, sender, parsed_data, len(emails),
                    user_email=user_email)
        except Exception as _fdai_err:
            print(f"[first-digest-ai] pre-render pass skipped "
                  f"(non-fatal): {_fdai_err}")

        if _already_sent_recently(db, user_id, job_id, user_email,
                                 allow_repeat=allow_repeat):
            return

        success = sender.generate_and_send(recipient_emails, parsed_data, len(emails))

        if not success:
            raise ValueError(f"Failed to send digest email to any recipient ({recipient_emails})")

        print(f"Digest sent to {recipient_emails}")
        try:
            # A quiet-start placeholder is not a briefing; do not tick.
            if not getattr(sender, '_quiet_start_took_over', False):
                from lifecycle import note_founder_checkin_digest
                note_founder_checkin_digest(db, user)
        except Exception as _fc_err:
            print(f"[founder-checkin] note skipped: {_fc_err}")

        # DIGEST 2.0 shadow (default OFF). After the customer's REAL digest
        # has already sent, generate a 2.0 copy of the same account and send
        # it ONLY to the founder. Must not delay, alter, or persist against
        # their data. See docs/DIGEST_THAT_WORKS_2026-08-14.md §5b.
        try:
            import oneshot_digest as _oshadow
            _oshadow.maybe_spawn_shadow(user_id, user_email)
        except Exception as _oshadow_err:
            print(f"[oneshot-shadow] spawn skipped (non-fatal): {_oshadow_err}")

        # MEMBER-DARK DETECTOR (karina.rousou 2026-06-23 P0). The household
        # digest fans out to every member + co-parent, but the job reports
        # success as long as ANY recipient (usually the primary) got it. A
        # paying partner whose per-recipient send fails would otherwise go dark
        # for days with no signal anywhere. generate_and_send now records which
        # recipients failed; if a failed one is an ACTIVE household MEMBER (a
        # paying account, not just a co-parent), alert the founder immediately.
        # Fully fail-open: the digest already shipped, so any error here is
        # logged and never propagates.
        try:
            failed = getattr(sender, '_recipient_send_failures', None) or []
            if failed:
                failed_set = {(e or '').strip().lower() for e in failed}
                u = db.get_user(user_id) or {}
                hh_id = u.get('household_id')
                member_emails = {}
                if hh_id:
                    for m in (db.fetch_active_users_for_household(hh_id) or []):
                        member_emails[(m.get('email') or '').strip().lower()] = m
                dark_members = [e for e in failed_set if e in member_emails]
                dark_others = [e for e in failed_set if e not in member_emails]
                if dark_members:
                    try:
                        from notifications import send_alert_email
                        body = (
                            "A household digest sent successfully to some "
                            "recipients but FAILED for a paying member:\n\n"
                            + "\n".join(f"  - {e} (household member)"
                                        for e in sorted(dark_members))
                        )
                        if dark_others:
                            body += "\n" + "\n".join(
                                f"  - {e} (co-parent / extra recipient)"
                                for e in sorted(dark_others))
                        body += (
                            f"\n\nHousehold: {hh_id}\n"
                            f"Primary (job owner): {user_id}\n"
                            f"Sent OK to: {getattr(sender, '_recipient_send_ok', [])}\n\n"
                            "Check Resend for a bounce/suppression on the failed "
                            "address, or re-send via "
                            "/admin/send-digest/<email>?key=...&self=1"
                        )
                        send_alert_email(
                            "DailyNest: a paying member did not get today's digest",
                            body)
                        print(f"[member-dark] ALERT sent — dark members: "
                              f"{sorted(dark_members)}")
                    except Exception as _ae:
                        print(f"[member-dark] alert failed (non-fatal): {_ae}")
                else:
                    print(f"[member-dark] non-member recipients failed: "
                          f"{sorted(dark_others)}")
        except Exception as _mde:
            print(f"[member-dark] detector skipped (non-fatal): {_mde}")

        # HISTORICAL CLEANUP SWEEP (radar_critic_sweep, 2026-06-13). Founder
        # directive: "the per-item review needs to run on EXISTING items for a
        # few days to ensure a historical cleanup." AFTER the send (never
        # blocks delivery), founder-first via CRITIC_SWEEP_ENABLED + the sweep
        # allowlist, capped per run so cost is bounded — the critic_reviewed_at
        # marker drains the whole backlog across days without re-reviewing.
        # Fully fail-open: the digest already shipped above, so any error here
        # is logged and never propagates.
        try:
            import radar_critic_sweep as _rcs
            if _rcs.sweep_enabled(user_email):
                _sweep_llm = None
                try:
                    import radar_critic as _rc
                    _sweep_llm = _rc.build_critic_llm_call()
                except Exception as _le:
                    print(f"[critic-sweep] llm unavailable (floor only): {_le}")
                _rcs.sweep_user(db, user_id, user_email,
                                limit=_rcs.DEFAULT_LIMIT, llm_call=_sweep_llm)
        except Exception as _swe:
            print(f"[critic-sweep] skipped (non-fatal): {_swe}")

        # DURABLE-JUDGMENT SWEEP (judge_sweep, 2026-07-06). Persists the judge's
        # verdict over the stored backlog the in-digest consumer never reaches:
        # after the send, founder-first via DURABLE_JUDGMENT_ENABLED, capped per
        # run (judge_reviewed_at drains the backlog across days). Uses the SAME
        # judge/context/fulfill-floor as the consumer and enriches on the real
        # Gmail body via source_fetcher. HIDE_AUTHORITY is on in prod, so a
        # sweep-hidden row holds at render. Fully fail-open: the digest already
        # shipped above, so any error here is logged and never propagates.
        try:
            import judge_sweep as _js
            if _js.sweep_enabled(user_email):
                _js_client = None
                _js_model = None
                try:
                    import yaml as _js_yaml
                    # VENDOR FAILOVER (2026-08-30): the judge sweep followed
                    # the dead Anthropic org too. llm_client remaps the
                    # config model name for the active vendor; OFF = stock
                    # Anthropic on ANTHROPIC_API_KEY, byte-identical.
                    import llm_client as _js_llm
                    _js_model = (_js_yaml.safe_load(open("config.yaml"))
                                 .get("claude", {}).get("model")) or "claude-sonnet-4-6"
                    if not _js_llm.active_vendor_key_present():
                        raise RuntimeError("no key for the active vendor")
                    _js_client = _js_llm.make_client(timeout=60.0)
                except Exception as _jce:
                    print(f"[judge-sweep] client unavailable (skip): {_jce}")
                    _js_client = None

                def _js_source_fetcher(sid, _gc=gmail_client):
                    # Real Gmail body for enrichment (F4b). Returns None when the
                    # body can't be fetched, so the sweep's conservative rule
                    # treats it as "body not available".
                    try:
                        if not _gc or not sid:
                            return None
                        em = _gc._get_email_details(sid)
                        if em:
                            return em.get('body') or em.get('snippet') or ''
                    except Exception:
                        return None
                    return None

                if _js_client is not None:
                    _js.sweep_user(db, user_id, user_email,
                                   client=_js_client, model=_js_model,
                                   limit=_js.DEFAULT_LIMIT,
                                   source_fetcher=_js_source_fetcher)
        except Exception as _jse:
            print(f"[judge-sweep] skipped (non-fatal): {_jse}")

        # Founder A/B (2026-05-31): alongside the normal scheduled digest, also
        # send the NEW-system holistic briefing so the founder gets BOTH at her
        # 7am send time to compare. Founder-gated + fully fail-open: any error
        # here is logged and NEVER affects the digest that already shipped above.
        try:
            _ab_email = (user.get('email') or '').strip().lower()
            if _ab_email in HOLISTIC_AB_EMAILS:
                from email_service import send_email as _ab_send
                _ab = generate_holistic_briefing(user_id)
                _ab_subj = (f"DailyNest — new-system preview "
                            f"({datetime.now().strftime('%b %-d')})")
                _ab_send(_ab_email, _ab_subj, _ab['briefing_html'])
                _ab_cost = round(_ab.get('input_tokens', 0) * 3 / 1e6
                                 + _ab.get('output_tokens', 0) * 15 / 1e6, 4)
                print(f"[holistic A/B] new-system briefing sent to {_ab_email} "
                      f"(model {_ab.get('model')}, ~${_ab_cost})")
        except Exception as _abe:
            print(f"[holistic A/B] skipped (non-fatal): {_abe}")

        # Save parsed items to child history timeline
        try:
            db.save_history_items(user_id, parsed_data)
        except Exception as e:
            print(f"[History] Warning: failed to save history items: {e}")

        # Persist extracted entities (people, places, activities, season periods)
        # and kid_profile signals (current school/teacher/grade/classroom/
        # activities). These power the per-kid timeline page and the dashboard
        # "People in your world" stats. Failure here is non-fatal — the digest
        # already shipped.
        try:
            entities_saved = 0
            for ent in parsed_data.get('entities', []) or []:
                etype = (ent.get('type') or '').strip().lower()
                name = (ent.get('name') or '').strip()
                kid = (ent.get('child') or 'Family').strip()
                if not etype or not name:
                    continue
                eid = db.upsert_extracted_entity(
                    user_id=user_id,
                    child_name=kid,
                    entity_type=etype,
                    name=name,
                    role_hint=(ent.get('role_hint') or None),
                    source_email_id=(ent.get('gmail_id') or None),
                )
                if eid:
                    entities_saved += 1
            profiles_saved = 0
            for sig in parsed_data.get('kid_profile_signals', []) or []:
                kid = (sig.get('child') or '').strip()
                if not kid or kid.lower() in ('family', 'unknown', 'both', ''):
                    continue
                activities = sig.get('activities') or []
                pid = db.update_kid_profile(
                    user_id=user_id,
                    child_name=kid,
                    school=sig.get('school'),
                    teacher=sig.get('teacher'),
                    grade=sig.get('grade'),
                    classroom=sig.get('classroom'),
                    activities=activities if activities else None,
                    source_email_id=(sig.get('gmail_id') or None),
                    # HOW this signal's kid was determined. 'kid_named' when
                    # the email named the kid; a resolution source when the
                    # parser resolved an unknown-kid signal from an existing
                    # deterministic store (Sept class audit GAP 1a).
                    resolution_source=(sig.get('kid_resolution_source') or None),
                    resolution_detail=(sig.get('kid_resolution_detail') or None),
                )
                if pid:
                    profiles_saved += 1
            if entities_saved or profiles_saved:
                print(f"[Memory] Saved {entities_saved} entit(ies), "
                      f"{profiles_saved} kid profile signal(s) for user {user_id}")
        except Exception as e:
            print(f"[Memory] Warning: failed to persist entities/profiles: {e}")

        # Persist class_life narratives. Saturday recap reads back 7
        # days of these to build the per-kid magazine block, so we
        # need them stored even if Mon-Fri digests already rendered.
        # Failure is non-fatal — daily digest already shipped.
        try:
            class_life_saved = 0
            for cl in parsed_data.get('class_life', []) or []:
                kid = (cl.get('child') or '').strip()
                narrative = (cl.get('narrative') or '').strip()
                if not kid or not narrative:
                    continue
                rid = db.upsert_class_life_entry(
                    user_id=user_id,
                    child_name=kid,
                    narrative=narrative,
                    headline_phrase=cl.get('headline_phrase') or None,
                    source_email_id=cl.get('gmail_id') or None,
                    source_subject=cl.get('source_subject') or None,
                )
                if rid:
                    class_life_saved += 1
            if class_life_saved:
                print(f"[Memory] Saved {class_life_saved} class_life narrative(s) for user {user_id}")
        except Exception as e:
            print(f"[Memory] Warning: failed to persist class_life: {e}")

        # A parked freeze is not a delivered letter (see
        # _finalize_freeze_park) — close it non-sending, skip the
        # delivery bookkeeping.
        if _finalize_freeze_park(db, job_id, sender):
            return parsed_data

        _finalize_digest_job(db, job_id, cleanup=True)
        return parsed_data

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

    Shape:
      1. Scan every active member's inbox via _collect_household_raw_emails.
         Per-member resilience: a revoked-token / scan failure for one
         member is logged and skipped; the rest of the inboxes still
         contribute to the digest.
      2. Preserve mailbox-local identities and deduplicate only identical
         available original content across inboxes before extraction.
      3. The post-scan pipeline (parse, hallucination guard, persist
         events/actions, kid discovery, build digest, send) is delegated
         to run_digest_for_user via the internal _preloaded_emails hatch,
         using primary_user_id as the "owning user" for state writes,
         kid lookups, learned patterns, and digest_history attribution.
      4. The send stage targets db.fetch_household_recipients(household_id),
         which already returns members + digest_recipients deduped.

    For a 1-person household (everyone today, post-migration), this is
    byte-identical to the legacy per-user path: one inbox → no dedup
    collapses → primary_user_id == the single member → recipients ==
    member email + their digest_recipients.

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

    # FIRST-SEND READINESS GATE (FIRST_DIGEST_ON_SCHEDULE_ENABLED, default
    # OFF, 2026-08-04). Under the first-touch redesign a brand-new customer's
    # first REAL digest is the next regularly scheduled one — but only once
    # her signup backfill has finished, so it isn't a thin "Your day's clear"
    # first impression. One seam here, BEFORE the solo shortcut, so scheduled
    # AND catch_up both route through it (direct run_digest_for_user callers
    # — admin manual sends — deliberately bypass; that path stays the manual
    # override). Condition: this household has NO prior digest_history send
    # AND an initial_scan job for the primary is CURRENTLY status='running'.
    # 'running', NOT "not yet succeeded", on purpose: a FAILED backfill must
    # never hold a send (the failure ladder's whole point — the gate holds at
    # most ~90min past schedule via expire_stale_digest_jobs' 30-min bound +
    # one retry, then catch-up sends whatever exists). Fail-open: any error
    # here SENDS. Flag OFF = this block is a no-op, byte-identical.
    try:
        import digest_safety_gate as _dn_gate_fd
        if _dn_gate_fd.first_digest_on_schedule_enabled():
            # 2026-09-09: was raw SQL against a raw SQLite handle (a hand-built
            # IN(...) placeholder string, SQLite-only ? marks); now real
            # methods on both backends.
            _member_ids = [m['id'] for m in members]
            _has_history = db.has_digest_history_for_any(_member_ids)
            _backfill_running = False
            if not _has_history:
                _backfill_running = db.has_running_initial_scan_job(_stop_owner_uid)
            if not _has_history and _backfill_running:
                if not job_id:
                    job_id = db.create_digest_job(_stop_owner_uid,
                                                  trigger_source='direct')
                    _job_trigger_source = 'direct'
                print(f"[first-digest-gate] skipping household digest for "
                      f"household {household_id} (job {job_id}) — first-send "
                      f"backfill still running; catch-up will send after it "
                      f"completes")
                try:
                    db.complete_digest_job(
                        job_id, status='skipped',
                        error='first_digest_backfill_pending')
                except Exception as _fg_mark_err:
                    print(f"[first-digest-gate] job mark failed (non-fatal): "
                          f"{_fg_mark_err}")
                return None
    except Exception as _fg_err:
        print(f"[first-digest-gate] readiness check failed open (sending): "
              f"{_fg_err}")

    # Solo household → shortcut to the legacy per-user path. The household
    # path produces an identical result for a single-member household, but
    # taking the explicit shortcut keeps the every-day production path
    # off the merge code while paired households are still rare.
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

    # Paired (2+ member) household → merge-then-extract path.
    merged_emails, _members, primary_user_id, _health_failures = \
        _collect_household_raw_emails(
            household_id, db, force_saturday_recap=force_saturday_recap,
        )

    # Resolve recipient list from the household roster (members +
    # digest_recipients) unless the caller forced a list.
    _scheduled_recipients = not recipient_emails
    if not recipient_emails:
        roster = db.fetch_household_recipients(household_id) or []
        recipient_emails = [r['email'] for r in roster if r.get('email')]
        # Ensure the primary's email is first (matches the legacy per-user
        # behavior where the account holder's address leads the list — the
        # digest_sender uses position 0 for the digest_history attribution).
        primary_user = db.get_user(primary_user_id)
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
        _preloaded_emails=merged_emails,
        _inbox_health_failures=_health_failures,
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


def run_week_ahead_for_user(user_id: str, job_id: str = None, test_mode: bool = False):
    """
    Run the Week Ahead workflow for a specific user.
    Pulls upcoming events from the pending_events table for the next 7 days,
    and re-scans recent emails for action items, then sends a Week Ahead email.
    """
    from auth import get_user_credentials

    config = load_config()
    db = Database()

    if not job_id:
        job_id = db.create_digest_job(user_id, trigger_source='week_ahead')

    try:
        user = db.get_user(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")
        user_tz = (user.get('timezone') or 'America/New_York')  # V11: parent-local "today"

        # Build recipient list
        recipients = db.get_user_recipients(user_id)
        recipient_emails = [r['email'] for r in recipients]
        user_email = user.get('email')
        if user_email and user_email not in recipient_emails:
            recipient_emails.insert(0, user_email)

        if not recipient_emails:
            raise ValueError("No recipients configured")

        # Get upcoming events from the database (next 7 days)
        # USER_LOCAL_AS_OF (default OFF): same parent-local anchor as the daily
        # digest. This is a scheduled customer send too (scheduler.py), so the
        # identical evening-window drop applies. OFF -> None -> byte-identical.
        events = db.get_week_ahead_events(
            user_id, as_of=_user_local_as_of(user_tz))
        print(f"[WeekAhead] Found {len(events)} upcoming events for user {user.get('email')}")

        # Re-scan recent emails to find action items with upcoming deadlines
        action_items = []
        gmail_client = None
        try:
            creds = get_user_credentials(user_id)
            if creds:
                from googleapiclient.discovery import build
                from gmail_client import GmailClient
                import google_auth_httplib2, httplib2

                gmail_client = GmailClient.__new__(GmailClient)
                gmail_client.credentials_dir = None
                gmail_client.creds = creds
                http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
                gmail_client.service = build('gmail', 'v1', http=http)

                scanner = SmartScanner(
                    gmail_client=gmail_client,
                    model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
                    user_id=user_id,
                    db=db,
                )
                emails = scanner.scan(hours_back=168)  # 7 days back

                if emails:
                    user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
                    prefs = db.get_user_priorities(user_id)
                    # Pass full child dicts so the parser uses school + keywords for routing.
                    known_children_full = [c for c in db.get_user_children(user_id) if c.get('name')]
                    parser = ClaudeParser(
                        model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
                        user_name=user_name,
                        priorities=prefs.get('priorities'),
                        watch_keywords=prefs.get('watch_keywords'),
                        skip_topics=prefs.get('skip_topics'),
                        known_children=known_children_full,
                        user_id=user_id,
                        db=db,
                        timezone=user_tz,
                    )
                    parsed_data = parser.parse_emails(emails)
                    action_items = parsed_data.get('action_items', [])
                    print(f"[WeekAhead] Found {len(action_items)} action items from email scan")
        except Exception as e:
            print(f"[WeekAhead] Email scan for action items failed (continuing with events only): {e}")

        # Filter action items by user's known children (if any added)
        known_children = db.get_user_children(user_id)
        if known_children and action_items:
            known_names = {c['name'].strip().lower() for c in known_children if c.get('name')}

            def action_matches_user_kids(item):
                child = (item.get('child') or '').strip().lower()
                if not child or child in ('family', 'both', 'unknown'):
                    return True
                return child in known_names

            before_count = len(action_items)
            action_items = [a for a in action_items if action_matches_user_kids(a)]
            print(f"[WeekAhead] Filtered action items to known kids: {before_count} -> {len(action_items)}")

        # Filter out done action items and add done URLs
        base_url = config.get('web_server', {}).get('base_url', 'https://dailynest.io')
        try:
            filtered = []
            for item in action_items:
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
                    source_subject=item.get('source_subject_full') or '',
                    item_type='action',
                    activity_type=_normalize_activity_type(item.get('activity_type')),
                    priority=bool(item.get('priority')),
                    thread_id=item.get('thread_id') or '',
                    event_group_id=item.get('event_group_id'),
                    parent_actionable=item.get('parent_actionable'),
                    door_kid_source=_door_kid_source_of(item),
                )
                if not db.is_action_done(action_id):
                    item['_action_id'] = action_id
                    item['_done_url'] = f"{base_url}/done/{action_id}"
                    filtered.append(item)
            action_items = filtered
        except Exception as e:
            print(f"[WeekAhead] Warning: could not filter done actions: {e}")

        # Send the Week Ahead email
        sender = DigestSender(gmail_client, base_url, db, user_id=user_id)
        success = sender.send_week_ahead(recipient_emails, events, action_items, test_mode=test_mode)

        if not success:
            raise ValueError(f"Failed to send week ahead email to any recipient ({recipient_emails})")

        print(f"[WeekAhead] Sent to {recipient_emails}")
        # V4: post-send completion must not flip a delivered email to 'failed'.
        _finalize_digest_job(db, job_id)
        return {'events': events, 'action_items': action_items}

    except Exception as e:
        import traceback
        error_msg = f"{type(e).__name__}: {e}"
        full_tb = traceback.format_exc()
        print(f"[WeekAhead] FAILED for user {user_id}: {error_msg}")
        print(full_tb)
        db.complete_digest_job(job_id, status='failed', error=error_msg)

        try:
            user_email = user.get('email', user_id) if user else user_id
            from web_server import _send_admin_alert
            _send_admin_alert(
                f"Week Ahead failed for {user_email}",
                f"User: {user_email}\nJob ID: {job_id}\n\n{full_tb}"
            )
        except Exception:
            pass

        raise
