"""Source-proven, delivery-day rows for the optional Digest opening.

The writer may classify an existing row. This module only validates that
metadata and selects already-rendered rows; it never writes new parent copy.

Every family gets it when DAY_HIGHLIGHTS_ENABLED is on (founder 2026-09-26,
"ship fleet wide"). DAY_HIGHLIGHTS_ACCOUNTS, if set, may only narrow it to the
named addresses, for a fast rollback without a deploy.

SUNSET: keep DAY_HIGHLIGHTS_ENABLED as the never-open kill switch; delete
DAY_HIGHLIGHTS_ACCOUNTS after two clean fleet weeks graded off delivered HTML.
"""
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime


_CATEGORIES = frozenset({'one_time_event', 'temporary_change', 'deadline'})
_MAX_QUOTE_CHARS = 500


# Preview diagnostics are deliberately context-local.  Scheduled Digest work
# never installs this collector, so these counters cannot cross a worker or
# become customer state.
_PREVIEW_DIAGNOSTICS = ContextVar('day_highlights_preview_diagnostics',
                                  default=None)
_DIAGNOSTIC_STAGES = frozenset({
    'writer_raw_initial', 'writer_raw_correction',
    'writer_normalized_initial', 'writer_normalized_correction',
    'post_binding_initial', 'post_binding_correction', 'post_validation',
    'post_finalize', 'rendered_output',
})
_DIAGNOSTIC_REJECTIONS = frozenset({
    'metadata', 'target_day', 'source_subject', 'source_mailbox',
    'source_quote', 'source_binding', 'source_identity', 'visibility',
    'category', 'signature', 'render_source_identity',
    'source_correction_semantic_change',
})


@contextmanager
def preview_diagnostics():
    """Collect fixed, aggregate counters for one preview thread only."""
    collector = {
        'version': 1,
        'stages': {stage: {} for stage in sorted(_DIAGNOSTIC_STAGES)},
        'rejections': {reason: 0 for reason in sorted(_DIAGNOSTIC_REJECTIONS)},
    }
    token = _PREVIEW_DIAGNOSTICS.set(collector)
    try:
        yield collector
    finally:
        _PREVIEW_DIAGNOSTICS.reset(token)


def preview_diagnostics_payload(collector):
    """Return the allowlisted, JSON-safe preview payload and nothing else."""
    if not isinstance(collector, dict):
        return None
    stages = {}
    for stage in sorted(_DIAGNOSTIC_STAGES):
        values = collector.get('stages', {}).get(stage, {})
        stages[stage] = {
            key: max(0, int(value or 0))
            for key, value in values.items()
            if key in ('tags', 'selected', 'marker', 'invocations')
        }
    return {
        'version': 1,
        'stages': stages,
        'rejections': {
            reason: max(0, int((collector.get('rejections') or {}).get(reason) or 0))
            for reason in sorted(_DIAGNOSTIC_REJECTIONS)
        },
    }


def _collector():
    value = _PREVIEW_DIAGNOSTICS.get()
    return value if isinstance(value, dict) else None


def _record(stage, *, tags=None, selected=None, marker=None, invocations=None,
            rejection=None):
    collector = _collector()
    if collector is None or stage not in _DIAGNOSTIC_STAGES:
        return
    target = collector['stages'][stage]
    for key, value in (('tags', tags), ('selected', selected), ('marker', marker),
                       ('invocations', invocations)):
        if value is not None:
            value = max(0, int(value or 0))
            # HTML and plaintext both select the same final rows. Keep the
            # output count as a snapshot, while writer stages may aggregate
            # across chunks.
            if key == 'selected':
                target[key] = max(target.get(key, 0), value)
            else:
                target[key] = target.get(key, 0) + value
    if rejection in _DIAGNOSTIC_REJECTIONS:
        collector['rejections'][rejection] += 1


def _highlight_tag_count(data):
    """Count metadata keys in writer-shaped dicts without retaining values."""
    if not isinstance(data, dict):
        return 0
    total = 0
    for key in ('events', 'action_items'):
        for row in data.get(key) or []:
            total += int(isinstance(row, dict) and 'day_highlight' in row)
    groups = data.get('source_groups') or []
    if isinstance(groups, dict):
        groups = [groups]
    for group in groups if isinstance(groups, list) else []:
        total += _highlight_tag_count(group)
    return total


def record_writer_raw(data):
    record_writer_raw_attempt(data, correction=False)


def record_writer_raw_attempt(data, correction=False):
    collector = _collector()
    if collector is None:
        return
    try:
        _record('writer_raw_correction' if correction else 'writer_raw_initial',
                tags=_highlight_tag_count(data), invocations=1)
    except Exception:
        pass


def record_normalized(parsed, correction=False):
    collector = _collector()
    if collector is None:
        return
    try:
        _record('writer_normalized_correction' if correction
                else 'writer_normalized_initial',
                tags=_highlight_tag_count(parsed), invocations=1)
    except Exception:
        pass


def record_bound(parsed, correction=False):
    collector = _collector()
    if collector is None:
        return
    try:
        _record('post_binding_correction' if correction else 'post_binding_initial',
                tags=_highlight_tag_count(parsed), invocations=1)
    except Exception:
        pass


def record_finalized(parsed):
    collector = _collector()
    if collector is None:
        return
    try:
        _record('post_finalize', tags=_highlight_tag_count(parsed), invocations=1)
    except Exception:
        pass


def record_validation_invocation():
    _record('post_validation', invocations=1)


def record_rejection(reason):
    _record('post_validation', rejection=reason)


def record_rendered_html(html):
    _record('rendered_output', marker=int('<!--dn-day-highlights-->' in (html or '')))


def _record_rendered_selection(selected, rejections):
    """Snapshot final selection because HTML and plaintext both inspect it."""
    collector = _collector()
    if collector is None:
        return
    collector['stages']['rendered_output']['selected'] = max(
        collector['stages']['rendered_output'].get('selected', 0),
        max(0, int(selected or 0)))
    for reason, count in (rejections or {}).items():
        if reason in _DIAGNOSTIC_REJECTIONS:
            collector['rejections'][reason] = max(
                collector['rejections'][reason], max(0, int(count or 0)))


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(value):
    return str(value or '').strip().lower()


def _narrowed_accounts():
    raw = os.environ.get('DAY_HIGHLIGHTS_ACCOUNTS') or ''
    return {_norm_email(part) for part in raw.split(',') if _norm_email(part)}


def pilot_enabled_for(email):
    """Fleet gate: the switch is on and the optional narrow list allows it."""
    if not _truthy(os.environ.get('DAY_HIGHLIGHTS_ENABLED')):
        return False
    narrowed = _narrowed_accounts()
    return not narrowed or _norm_email(email) in narrowed


def enabled_for(email, local_dt):
    """Same gate on every delivery day, Sunday included."""
    return bool(pilot_enabled_for(email))


def writer_enabled_for(email, today_iso):
    """Prompt gate based on the target delivery date, including advance runs."""
    from datetime import datetime
    try:
        local_dt = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return False
    return enabled_for(email, local_dt)


def _clean(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip()


def _norm(value):
    return _clean(value).casefold()


def normalize_highlight(raw):
    """Whitelist model metadata without deriving any editorial content."""
    if not isinstance(raw, dict):
        return None
    category = _clean(raw.get('category')).lower()
    as_of = _clean(raw.get('as_of'))[:10]
    confidence = _clean(raw.get('confidence')).lower()
    quote = _clean(raw.get('evidence_quote'))
    if (category not in _CATEGORIES or confidence != 'high' or not quote
            or len(quote) > _MAX_QUOTE_CHARS):
        return None
    try:
        datetime.strptime(as_of, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None
    return {'category': category, 'as_of': as_of, 'confidence': 'high',
            'evidence_quote': quote}


def _source_for(row, note, emails, mailbox_user_id=''):
    """Resolve exactly one source whose subject and body prove the tag."""
    want_subject = _norm(row.get('source_subject'))
    if not want_subject:
        return None, 'source_subject'
    row_mailbox = _clean(row.get('source_mailbox_user_id'))
    candidates = [source for source in (emails or [])
                  if isinstance(source, dict)
                  and _norm(source.get('subject')) == want_subject
                  and (not row_mailbox
                       or _clean(source.get('source_mailbox_user_id') or mailbox_user_id)
                       == row_mailbox)]
    if not candidates:
        subject_matches = [source for source in (emails or [])
                           if isinstance(source, dict)
                           and _norm(source.get('subject')) == want_subject]
        return None, 'source_mailbox' if subject_matches else 'source_subject'
    quote = _norm(note.get('evidence_quote'))
    supported = []
    for source in candidates:
        parts = [source] + [part for part in (source.get('source_parts') or [])
                            if isinstance(part, dict)]
        if quote and any(quote in _norm('\n'.join((
                str(part.get('subject') or source.get('subject') or ''),
                str(part.get('body') or '')))) for part in parts):
            supported.append(source)
    if len(supported) != 1:
        return None, 'source_quote'
    source = supported[0]
    bound_id = _clean(row.get('source_email_id'))
    source_id = _clean(source.get('gmail_id') or source.get('id'))
    if not _clean(row.get('_source_binding_ref')) or not bound_id or not source_id:
        return None, 'source_binding'
    if bound_id != source_id:
        return None, 'source_identity'
    return source, None


def validate_parsed_highlights(parsed, emails, today_iso, mailbox_user_id='',
                               defer_memory=False):
    """Drop only invalid tags; all normal Digest rows remain untouched."""
    parsed = parsed or {}
    record_validation_invocation()
    try:
        target_day = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        target_day = None
    for key, day_field in (('events', 'date'), ('action_items', 'deadline')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict) or 'day_highlight' not in row:
                continue
            note = normalize_highlight(row.get('day_highlight'))
            if (defer_memory and note and
                    _clean(row.get('source_kind')).casefold() == 'memory'):
                row['day_highlight'] = note
                continue
            try:
                row_day = datetime.strptime(
                    str(row.get(day_field) or '')[:10], '%Y-%m-%d').date()
            except (TypeError, ValueError):
                row_day = None
            source = None
            reason = 'metadata'
            if note and target_day and row_day == target_day \
                    and note.get('as_of') == target_day.isoformat():
                source, reason = _source_for(
                    row, note, emails, mailbox_user_id=mailbox_user_id)
            elif note:
                reason = 'target_day'
            source_id = _clean((source or {}).get('gmail_id')
                               or (source or {}).get('id'))
            subject = _clean((source or {}).get('subject'))
            if not source or not (source_id or subject):
                row.pop('day_highlight', None)
                record_rejection(reason or 'source_identity')
                continue
            note['_source_gmail_id'] = source_id
            note['_source_subject'] = subject
            note['_validated_row_signature'] = _row_signature(row, day_field)
            row['day_highlight'] = note
            _record('post_validation', tags=1)
    return parsed


def validate_restored_memory_highlights(parsed, emails, today_iso,
                                        mailbox_user_id='', source_proof=None):
    """Keep a MEMORY tag only after server-owned identity and source proof."""
    parsed = parsed or {}
    record_validation_invocation()
    target = _clean(today_iso)[:10]
    for key, day_field, kind in (('events', 'date', 'event'),
                                 ('action_items', 'deadline', 'action')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict) or _clean(row.get('source_kind')).casefold() != 'memory':
                continue
            note = normalize_highlight(row.get('day_highlight'))
            if not note:
                continue
            if (note.get('as_of') != target or
                    _clean(row.get(day_field))[:10] != target):
                row.pop('day_highlight', None)
                record_rejection('target_day')
                continue
            proof = None
            try:
                proof = source_proof(row, kind) if callable(source_proof) else None
            except Exception:
                proof = None
            valid = bool(note and target and note.get('as_of') == target and
                         _clean(row.get(day_field))[:10] == target and
                         isinstance(proof, dict))
            if valid:
                valid = (_clean(proof.get('control_id')) ==
                         _clean(row.get('_state_item_id')) and
                         _clean(proof.get('source_email_id')) and
                         _clean(proof.get('source_subject')) and
                         _clean(proof.get('source_mailbox_user_id')) ==
                         _clean(mailbox_user_id) and
                         _clean(row.get('source_email_id') or row.get('gmail_id')) ==
                         _clean(proof.get('source_email_id')) and
                         _clean(row.get('source_subject')) ==
                         _clean(proof.get('source_subject')) and
                         _clean(row.get('source_mailbox_user_id')) ==
                         _clean(proof.get('source_mailbox_user_id')))
            if valid:
                source = proof.get('source')
                body = str((source or {}).get('body') or '')
                if ((source or {}).get('truncated') or
                        (source or {}).get('body_truncated') or not body or
                        _clean((source or {}).get('gmail_id') or
                               (source or {}).get('id')) !=
                        _clean(proof.get('source_email_id')) or
                        _clean((source or {}).get('subject')) !=
                        _clean(proof.get('source_subject')) or
                        _clean((source or {}).get('source_mailbox_user_id')) !=
                        _clean(proof.get('source_mailbox_user_id'))):
                    valid = False
                else:
                    quote = _norm(note.get('evidence_quote'))
                    title = _norm(row.get('title') if kind == 'event' else row.get('task'))
                    clock_proven = False
                    # The quote must be present, while the exact source body
                    # must contain one same-context item/date sentence.
                    try:
                        target_date = datetime.strptime(target, '%Y-%m-%d')
                        contexts = re.split(r'[\r\n]+', body)
                        context_match = None
                        month = target_date.strftime('%B')
                        month_pattern = (r'(?:' + month + r'|' + month[:3] +
                                         (r't?' if month == 'September' else '') + r')\.?')
                        title_variants = [title]
                        if ':' in title:
                            suffix = title.rsplit(':', 1)[-1].strip()
                            if suffix and suffix not in title_variants:
                                title_variants.append(suffix)
                        for context in contexts:
                            candidate = _norm(context)
                            matched_title = next((variant for variant in title_variants
                                                  if variant and variant in candidate), '')
                            if not (matched_title and
                                    re.search(r'\b%s\b' % target_date.strftime('%A'), candidate, re.I) and
                                    re.search(r'\b%s\b[^,;:]{0,12}\b%d(?:st|nd|rd|th)?\b' %
                                              (month_pattern, target_date.day), candidate, re.I)):
                                continue
                            if kind == 'event' and _clean(row.get('time')):
                                clock = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?',
                                                   _clean(row.get('time')), re.I)
                                if clock and not re.search(
                                        r'\b%s(?::%s)?(?:\s*[-–]\s*\d{1,2}:\d{2})?\s*%s\.?m\.?\b' %
                                        (int(clock.group(1)), clock.group(2) or '00',
                                         clock.group(3)), candidate, re.I):
                                    continue
                                if clock:
                                    clock_proven = True
                            context_match = candidate
                            break
                    except (TypeError, ValueError):
                        context_match = None
                    # The source context itself is authoritative once exact
                    # durable identity and untruncated body proof pass. A
                    # model paraphrase may fail verbatim quote matching, but
                    # it cannot pass without the same title/day/clock line.
                    valid = bool(title and context_match and
                                 (clock_proven or (quote and quote in _norm(body))))
            if not valid:
                row.pop('day_highlight', None)
                record_rejection('source_binding')
                continue
            note['_source_gmail_id'] = _clean(proof.get('source_email_id'))
            note['_source_subject'] = _clean(proof.get('source_subject'))
            note['_validated_row_signature'] = _row_signature(row, day_field)
            note['_memory_source_proof'] = True
            row['day_highlight'] = note
            _record('post_validation', tags=1)
    return parsed


def _clock_signature(value):
    """Match the renderer's accepted clock formats for signature stability."""
    text = _clean(value).replace('.', '')
    stamped = re.match(r'^\d{4}-\d{2}-\d{2}[T ](\d{2}:\d{2})', text)
    if stamped:
        return stamped.group(1)
    for fmt in ('%I:%M %p', '%I %p', '%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(text.upper(), fmt).strftime('%H:%M')
        except ValueError:
            continue
    return ''


def _event_day_signature(row):
    """Treat a renderer-added matching clock as the same event fact."""
    raw = _clean(row.get('date'))
    day = raw[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', raw) else raw
    stamped_clock = _clock_signature(raw)
    time_clock = _clock_signature(row.get('time'))
    if stamped_clock and time_clock and stamped_clock != time_clock:
        return f'{day}|{stamped_clock}!{time_clock}'
    return f'{day}|{stamped_clock or time_clock}'


def _row_signature(row, day_field):
    """A later repair invalidates a pre-repair tag instead of retargeting it."""
    day_value = (_event_day_signature(row) if day_field == 'date'
                 else _clean(row.get(day_field)))
    title_key = 'title' if day_field == 'date' else 'task'
    return [_clean(row.get(title_key)), day_value] + [
        _clean(row.get(field)) for field in (
            'time', 'end_time', 'child', 'location', 'description', 'urgency',
            'gmail_id', 'source_email_id', 'source_subject',
            'source_mailbox_user_id', '_source_binding_ref')]


# Position of the kid label inside _row_signature's list.
_CHILD_SIGNATURE_INDEX = 4


def _signature_candidates(row, day_field):
    """The signature forms that still describe THIS row.

    The kid-tag audit (`oneshot_digest._one_brain_audit_kid_pills`) blanks
    a pill the row's own evidence cannot prove. That is a change of CLAIM,
    not of fact: same title, same day, same time, same source. A tag
    validated against the older label still describes this event, so the
    pre-audit label is an accepted form here -- otherwise blanking a pill
    would silently drop the row's day highlight.
    """
    expected = _row_signature(row, day_field)
    forms = [expected]
    was = _clean(row.get('_kid_tag_was'))
    if was and was != expected[_CHILD_SIGNATURE_INDEX]:
        relabelled = list(expected)
        relabelled[_CHILD_SIGNATURE_INDEX] = was
        forms.append(relabelled)
    return forms


def _signature_matches_row(stored, row, day_field):
    """Accept the pre-clock-stamp event form without hiding fact changes."""
    forms = _signature_candidates(row, day_field)
    if stored in forms:
        return True
    if day_field != 'date' or not isinstance(stored, list):
        return False
    raw_date = _clean(row.get('date'))
    stamped_clock = _clock_signature(raw_date)
    time_clock = _clock_signature(row.get('time'))
    if stamped_clock and stamped_clock != time_clock:
        return False
    day = raw_date[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', raw_date) else raw_date
    for form in forms:
        legacy = list(form)
        legacy[1] = raw_date
        if stored == legacy:
            return True
        legacy[1] = day
        if stored == legacy:
            return True
    return False


def _fallback_source_proof(row):
    """Return source identity only for a row with the normal source control."""
    if not isinstance(row, dict):
        return None
    if _clean(row.get('source_kind')).casefold() != 'email':
        return None
    source_id = _clean(row.get('source_email_id') or row.get('gmail_id'))
    subject = _clean(row.get('source_subject'))
    mailbox = _clean(row.get('source_mailbox_user_id'))
    if (not source_id or not subject or not mailbox
            or not _clean(row.get('_source_binding_ref'))):
        return None
    return source_id, subject


def _fallback_is_recurring_baseline(row):
    """Exclude rows explicitly marked as recurring or baseline facts."""
    for field in (
            'recurrence', 'recurrence_rule', 'recurring', 'is_recurring',
            'repeat', 'frequency', 'baseline', 'is_baseline', 'routine',
            'is_routine', '_recurrence', '_baseline', '_recurring'):
        value = row.get(field)
        if value not in (None, '', False, 0, '0', 'false', 'False', 'none',
                         'None'):
            return True
    layer = _clean(row.get('_editorial_layer') or row.get('layer')).casefold()
    return layer in {'baseline', 'routine', 'recurring'}


def _fallback_row(row, kind, day_field, today_iso):
    """Build neutral metadata for one already-finalized must-know row."""
    if not isinstance(row, dict) or row.get('day_highlight') is not None:
        return None
    if (_clean(row.get('_editorial_layer') or row.get('layer')).casefold()
            != 'must_know'):
        return None
    if not _one_brain_explicit_day(row.get(day_field), today_iso):
        return None
    if _fallback_is_recurring_baseline(row):
        return None
    source = _fallback_source_proof(row)
    if source is None:
        return None
    source_id, subject = source
    return {
        '_fallback': True,
        '_source_gmail_id': source_id,
        '_source_subject': subject,
    }


def _one_brain_explicit_day(value, today_iso):
    """Match a fully normalized date, including a stamped event clock."""
    raw = _clean(value)
    try:
        parsed = datetime.strptime(raw[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return False
    return (len(raw) >= 10 and raw[4] == '-' and raw[7] == '-'
            and parsed.date().isoformat() == str(today_iso)[:10])


def collect_highlights(parsed, visible, today_iso):
    """Return at most three validated, final visible delivery-day rows."""
    ranked = []
    order = {'one_time_event': 0, 'temporary_change': 1, 'deadline': 2}
    rejected = {}

    def reject(reason):
        rejected[reason] = rejected.get(reason, 0) + 1

    for kind, key, day_field in (('event', 'events', 'date'),
                                 ('action', 'action_items', 'deadline')):
        for index, row in enumerate((parsed or {}).get(key) or []):
            if not isinstance(row, dict):
                continue
            if not visible(row):
                # Preserve the renderer's existing visibility call for every
                # row, but count only a tagged row as a highlight rejection.
                if isinstance(row.get('day_highlight'), dict):
                    reject('visibility')
                continue
            note = row.get('day_highlight')
            if not isinstance(note, dict):
                fallback = _fallback_row(row, kind, day_field, today_iso)
                if fallback is not None:
                    rank = 0 if kind == 'event' else 2
                    ranked.append((rank, index, kind, row, fallback))
                continue
            category = note.get('category')
            if category not in order:
                reject('category')
                continue
            if (note.get('as_of') != str(today_iso)[:10]
                    or _clean(row.get(day_field))[:10] != str(today_iso)[:10]):
                reject('target_day')
                continue
            signature_row = row
            if note.get('_memory_source_proof'):
                signature_row = dict(row)
                signature_row.update({
                    'gmail_id': note.get('_source_gmail_id'),
                    'source_email_id': note.get('_source_gmail_id'),
                    'source_subject': note.get('_source_subject'),
                })
            snapshot = note.get('_opening_snapshot')
            used_snapshot = False
            if not _signature_matches_row(
                    note.get('_validated_row_signature'), signature_row, day_field):
                if not isinstance(snapshot, dict):
                    reject('signature')
                    continue
                snapshot_row = dict(snapshot)
                snapshot_day = _clean(snapshot_row.get(day_field))[:10]
                snapshot_source = (_clean(snapshot_row.get('source_email_id')
                                           or snapshot_row.get('gmail_id')),
                                   _clean(snapshot_row.get('source_subject')))
                note_source = (_clean(note.get('_source_gmail_id')),
                               _clean(note.get('_source_subject')))
                if (snapshot_day != str(today_iso)[:10]
                        or not all(note_source)
                        or snapshot_source != note_source
                        or not _signature_matches_row(
                            note.get('_validated_row_signature'),
                            snapshot_row, day_field)):
                    reject('signature')
                    continue
                display_row = snapshot_row
                used_snapshot = True
            else:
                display_row = row
            if (_clean(note.get('_source_gmail_id'))
                    and _clean(note.get('_source_gmail_id'))
                    != _clean(display_row.get('source_email_id')
                              or display_row.get('gmail_id'))
                    and not note.get('_memory_source_proof')):
                reject('render_source_identity')
                continue
            if note.get('_memory_source_proof') and not used_snapshot:
                # Keep the normal body row's current source, but render the
                # opening from a source-identity copy proven above.
                display_row = dict(row)
                display_row['gmail_id'] = note.get('_source_gmail_id')
                display_row['source_email_id'] = note.get('_source_gmail_id')
                display_row['source_subject'] = note.get('_source_subject')
            ranked.append((order[category], index, kind, display_row, note))
    ranked.sort(key=lambda item: (item[0], item[1]))
    selected = [(kind, row, note) for _rank, _index, kind, row, note in ranked[:3]]
    _record_rendered_selection(len(selected), rejected)
    return selected
