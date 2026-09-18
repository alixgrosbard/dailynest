"""Deterministic source transport for the existing one-shot editorial writer."""

from dataclasses import dataclass
from collections import OrderedDict
from datetime import date as _date
from datetime import timedelta as _timedelta
import hashlib
import json
import re
import secrets


class SourceBindingError(ValueError):
    pass


_ARCHIVE_SNAPSHOTS = OrderedDict()
_ARCHIVE_SNAPSHOT_CAP = 512
INVALID_ARCHIVE_SNAPSHOT = object()


def _hold_archive_snapshot(snapshot):
    token = secrets.token_urlsafe(24)
    _ARCHIVE_SNAPSHOTS[token] = snapshot
    while len(_ARCHIVE_SNAPSHOTS) > _ARCHIVE_SNAPSHOT_CAP:
        _ARCHIVE_SNAPSHOTS.popitem(last=False)
    return token


def take_archive_snapshot(row):
    """Consume server-held plaintext only when its row binding is unchanged."""
    token = str((row or {}).pop('_source_archive_token', '') or '')
    snapshot = _ARCHIVE_SNAPSHOTS.pop(token, None)
    if not isinstance(snapshot, dict):
        return None
    expected = (str((row or {}).get('_source_binding_ref') or ''),
                str((row or {}).get('gmail_id') or ''),
                str((row or {}).get('source_mailbox_user_id') or ''))
    actual = (snapshot.get('source_ref'), snapshot.get('source_email_id'),
              snapshot.get('source_mailbox_user_id'))
    return snapshot if actual == expected and all(expected) \
        else INVALID_ARCHIVE_SNAPSHOT


@dataclass(frozen=True)
class SourceEntry:
    source_ref: str
    root_gmail_id: str
    subject: str
    sender: str
    body: str
    parent_ref: str = ''
    kind: str = 'gmail'
    mailbox_user_id: str = ''
    archive_body: str = ''
    raw_html: str = ''
    truncated: bool = False
    thread_id: str = ''
    message_id: str = ''
    in_reply_to: str = ''
    references: str = ''


@dataclass(frozen=True)
class SourceRegistry:
    account_scope: str
    entries: tuple

    @property
    def by_ref(self):
        return {entry.source_ref: entry for entry in self.entries}


def _ref(scope, root_id, kind, locator, body):
    material = '\x1f'.join((str(scope), str(root_id), str(kind),
                            str(locator), hashlib.sha256(
                                str(body or '').encode()).hexdigest()))
    return 'osrc_' + hashlib.sha256(material.encode()).hexdigest()[:24]


def build_registry(emails, account_scope, mailbox_user_id=''):
    """Build a per-account registry; model-provided scope is never accepted."""
    entries = []
    for index, email in enumerate(emails or []):
        if not isinstance(email, dict):
            continue
        gid = str(email.get('gmail_id') or email.get('id') or '').strip()
        if not gid or gid.startswith(('fwd-', 'sms-')):
            continue
        subject = str(email.get('subject') or '')
        sender = str(email.get('sender') or '')
        body = str(email.get('body') or '')
        source_mailbox = str(email.get('source_mailbox_user_id')
                             or mailbox_user_id or '')
        archive_body = str(email.get('_source_archive_body')
                           if '_source_archive_body' in email else body)
        raw_html = str(email.get('_source_archive_raw_html')
                       if '_source_archive_raw_html' in email
                       else email.get('raw_html') or '')
        truncated = bool(email.get('truncated') or email.get('body_truncated'))
        thread_id = str(email.get('threadId') or email.get('thread_id') or '')
        message_id = str(email.get('message_id') or email.get('messageId') or '')
        in_reply_to = str(email.get('in_reply_to') or email.get('in-reply-to') or '')
        references = str(email.get('references') or '')
        root_ref = _ref(account_scope, gid, 'gmail', index, body)
        entries.append(SourceEntry(root_ref, gid, subject, sender, body,
                                   mailbox_user_id=source_mailbox,
                                   archive_body=archive_body, raw_html=raw_html,
                                   truncated=truncated, thread_id=thread_id,
                                   message_id=message_id,
                                   in_reply_to=in_reply_to,
                                   references=references))
        for part_index, part in enumerate(email.get('source_parts') or []):
            if not isinstance(part, dict) or not str(part.get('body') or '').strip():
                continue
            part_body = str(part.get('body') or '')
            locator = part.get('locator') or part.get('title') or part_index
            part_ref = _ref(account_scope, gid, part.get('kind') or 'attachment',
                            locator, part_body)
            entries.append(SourceEntry(
                part_ref, gid, subject, sender, part_body,
                parent_ref=root_ref, kind=str(part.get('kind') or 'attachment'),
                mailbox_user_id=source_mailbox, archive_body=archive_body,
                raw_html=raw_html, truncated=truncated,
                thread_id=thread_id, message_id=message_id,
                in_reply_to=in_reply_to, references=references))
    return SourceRegistry(str(account_scope or ''), tuple(entries))


def prompt_block(registry):
    """Render opaque refs and source-local bodies without exposing Gmail IDs."""
    blocks = []
    for entry in registry.entries:
        relation = f'\nParent source ref: {entry.parent_ref}' if entry.parent_ref else ''
        blocks.append(
            f'--- SOURCE {entry.source_ref} ({entry.kind}) ---{relation}\n'
            f'From: {entry.sender}\nSubject: {entry.subject}\nBody:\n{entry.body}')
    return '\n\n'.join(blocks)


def expand_source_groups(data):
    """Flatten writer groups while binding every child to its group ref."""
    result = dict(data or {})
    events = list(result.get('events') or [])
    actions = list(result.get('action_items') or [])
    groups = result.get('source_groups') or []
    if not isinstance(groups, list):
        raise SourceBindingError('source_groups must be a list')
    for group in groups:
        if not isinstance(group, dict):
            raise SourceBindingError('source group must be an object')
        ref = str(group.get('source_ref') or '').strip()
        if not ref:
            raise SourceBindingError('source group missing source_ref')
        for key, target in (('events', events), ('action_items', actions)):
            rows = group.get(key) or []
            if not isinstance(rows, list):
                raise SourceBindingError(f'source group {key} must be a list')
            for raw in rows:
                if not isinstance(raw, dict):
                    raise SourceBindingError(f'source group {key} row must be an object')
                row = dict(raw)
                row['source_ref'] = ref
                row['source_kind'] = 'email'
                row['_source_grouped_input'] = True
                target.append(row)
    result['events'] = events
    result['action_items'] = actions
    return result


def _norm(value):
    # Keep letters and numbers from every script.  Source evidence is an exact
    # normalized substring, so transliterating or deleting non-Latin words
    # would turn a valid citation into either an empty or generic one.
    return ' '.join(''.join(
        char if char.isalnum() else ' '
        for char in str(value or '').casefold()).split())


_GENERIC = {
    'see you there', 'please read', 'learn more', 'click here', 'thank you',
    'more information', 'please note', 'save the date',
}


def _evidence(entry, value, substantive=True):
    quote = _norm(value)
    haystack = _norm('\n'.join((entry.subject, entry.body)))
    words = [word for word in quote.split()
             if any(char.isalpha() for char in word)]
    non_ascii_letters = sum(
        1 for char in quote if char.isalpha() and not char.isascii())
    identifiable = len(words) >= 2 or non_ascii_letters >= 2
    if substantive and (not identifiable or quote in _GENERIC):
        raise SourceBindingError('source evidence is not substantive')
    if quote not in haystack:
        raise SourceBindingError('source evidence not found in cited source')


_MONTH_NUMBERS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2,
    'mar': 3, 'march': 3, 'apr': 4, 'april': 4,
    'may': 5, 'jun': 6, 'june': 6, 'jul': 7, 'july': 7,
    'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10, 'nov': 11, 'november': 11,
    'dec': 12, 'december': 12,
}
_MONTH_WORD = r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|' \
              r'may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|' \
              r'oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
_MONTH_RANGE_RE = re.compile(
    rf'\b(?P<month>{_MONTH_WORD})\s+(?P<start>\d{{1,2}})'
    rf'(?:st|nd|rd|th)?\s*(?:-|–|—|to|through|thru)\s*'
    rf'(?:(?P<end_month>{_MONTH_WORD})\s+)?'
    rf'(?P<end>\d{{1,2}})(?:st|nd|rd|th)?'
    rf'(?:\s*,?\s*(?P<year>19\d{{2}}|20\d{{2}}))?\b', re.I)
_MONTH_DATE_RE = re.compile(
    rf'\b(?P<month>{_MONTH_WORD})\s+(?P<day>\d{{1,2}})'
    rf'(?:st|nd|rd|th)?(?:\s*,?\s*(?P<year>19\d{{2}}|20\d{{2}}))?\b',
    re.I)
_ISO_DATE_RE = re.compile(
    r'(?<!\d)(?P<year>19\d{2}|20\d{2})[-/](?P<month>\d{1,2})'
    r'[-/](?P<day>\d{1,2})(?!\d)')
_COMPACT_DATE_RE = re.compile(
    r'(?<!\d)(?P<year>19\d{2}|20\d{2})(?P<month>\d{2})'
    r'(?P<day>\d{2})(?!\d)')
_US_DATE_RE = re.compile(
    r'(?<!\d)(?P<month>\d{1,2})/(?P<day>\d{1,2})/'
    r'(?P<year>19\d{2}|20\d{2})(?!\d)')


def _row_day(dated):
    match = re.match(r'\s*(?P<value>\d{4}-\d{2}-\d{2})',
                     str(dated or ''))
    if not match:
        return None
    try:
        return _date.fromisoformat(match.group('value'))
    except ValueError:
        return None


def _safe_date(year, month, day):
    try:
        return _date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return None


def _date_values_from_quote(quote, target_year):
    """Parse the small set of explicit date forms already used by sources."""
    text = str(quote or '')
    values = set()
    spans = []

    def add_range(match, start_month, end_month, start_day, end_day, year):
        chosen_year = int(year or target_year)
        first = _safe_date(chosen_year, start_month, start_day)
        last = _safe_date(chosen_year, end_month, end_day)
        if not first or not last or last < first:
            return False
        if (last - first).days > 370:
            return False
        values.update(first + _timedelta(days=offset)
                      for offset in range((last - first).days + 1))
        return True

    for match in _MONTH_RANGE_RE.finditer(text):
        start_month = _MONTH_NUMBERS[match.group('month').casefold()]
        end_month = _MONTH_NUMBERS[(match.group('end_month') or
                                    match.group('month')).casefold()]
        if not add_range(match, start_month, end_month, match.group('start'),
                         match.group('end'), match.group('year')):
            return None
        spans.append(match.span())

    for pattern in (_ISO_DATE_RE, _COMPACT_DATE_RE, _US_DATE_RE):
        for match in pattern.finditer(text):
            if any(start <= match.start() < end for start, end in spans):
                continue
            year = int(match.group('year'))
            day = _safe_date(year, match.group('month'), match.group('day'))
            if not day:
                return None
            values.add(day)
            spans.append(match.span())

    for match in _MONTH_DATE_RE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue
        month = _MONTH_NUMBERS[match.group('month').casefold()]
        year = int(match.group('year') or target_year)
        day = _safe_date(year, month, match.group('day'))
        if not day:
            return None
        values.add(day)
        spans.append(match.span())

    return values or None


def _explicit_date_evidence_status(quote, dated):
    """Return match, contradiction, or unsupported for explicit date forms.

    Unsupported text is deliberately neutral. The existing correction and
    source checker handle citations that cannot be interpreted here; this
    helper only blocks a date that is explicit and clearly different from the
    normalized row day.
    """
    target = _row_day(dated)
    if target is None:
        return 'unsupported'
    quote_norm = _norm(quote)
    if not quote_norm:
        return 'unsupported'
    # Do not treat one recognized substring as proof for a larger list or
    # range that this small parser cannot interpret as a whole.
    month_ranges = list(_MONTH_RANGE_RE.finditer(str(quote or '')))
    if re.search(r'\band\b', quote_norm, re.I):
        return 'unsupported'
    if re.search(r'\b(?:through|thru|to)\b', quote_norm, re.I):
        if not month_ranges:
            return 'unsupported'
    explicit_numeric = (r'(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|'
                        r'\d{1,2}/\d{1,2}/\d{4})')
    if re.search(explicit_numeric + r'\s*(?:-|–|—)\s*' +
                 explicit_numeric, quote_norm):
        return 'unsupported'
    values = _date_values_from_quote(quote, target.year)
    if not values:
        return 'unsupported'
    return 'match' if target in values else 'contradiction'


def _date_evidence_year_matches(entry, quote, dated):
    """Keep an explicit row year tied to the cited occurrence.

    A source may contain unrelated years in a footer, heading, or disclaimer.
    When the citation omits a year, any conflicting year anywhere in the
    evidence-bearing entry makes the ancestry exception unsafe. An explicit
    cited year must agree with the row, and its local occurrence is checked
    for conflicting years as well.
    """
    row_years = set(re.findall(r'\b20\d{2}\b', str(dated or '')))
    if not row_years:
        return True
    quote_norm = _norm(quote)
    haystack = _norm('\n'.join((entry.subject, entry.body)))
    if not quote_norm:
        return False
    quote_years = set(re.findall(r'\b20\d{2}\b', quote_norm))
    source_years = set(re.findall(r'\b20\d{2}\b', haystack))
    if quote_years:
        # An explicit year in the writer's citation must agree with the row;
        # the occurrence-level check below still rejects nearby conflicts.
        if not quote_years <= row_years:
            return False
    elif source_years - row_years:
        # With an omitted year, a distant heading or calendar-year label is
        # still evidence that this ancestry exception is unsafe. Stay
        # conservative rather than treating the unqualified date as proof.
        return False
    start = 0
    occurrences = []
    while True:
        position = haystack.find(quote_norm, start)
        if position < 0:
            break
        occurrences.append(position)
        start = position + max(1, len(quote_norm))
    if not occurrences:
        return False
    for position in occurrences:
        window = haystack[max(0, position - 80):
                          min(len(haystack), position + len(quote_norm) + 80)]
        years = set(re.findall(r'\b20\d{2}\b', window))
        # Any conflicting year in the cited occurrence's window makes this
        # exception unsafe, even if an unrelated same-window footer happens
        # to contain the row year too.
        if years and years - row_years:
            return False
    return True


def _reply_ancestry_proves_root(entry, roots, entries):
    """Accept quoted descendants only with provider-returned ancestry data.

    Thread IDs and RFC headers are transport metadata, not independently
    authenticated authorship claims; they only narrow an already supported
    source identity.
    """
    if not entry:
        return False
    by_ref = {candidate.source_ref: candidate for candidate in entries}
    selected = entry
    seen = set()
    while selected.parent_ref:
        if selected.source_ref in seen:
            return False
        seen.add(selected.source_ref)
        selected = by_ref.get(selected.parent_ref)
        if selected is None:
            return False
    if (not selected.mailbox_user_id or not selected.thread_id
            or not selected.message_id):
        return False
    if not roots or len(roots) < 2:
        return False
    if len({root.message_id for root in roots}) != len(roots):
        return False
    if any(not root.mailbox_user_id
           or root.mailbox_user_id != selected.mailbox_user_id
           or not root.thread_id
           or root.thread_id != selected.thread_id
           or not root.message_id for root in roots):
        return False
    ids = {root.message_id for root in roots}
    edges = {
        candidate.message_id: {
            token for token in
            (candidate.in_reply_to + ' ' + candidate.references).split()
            if token.strip() and token.strip() in ids
        }
        for candidate in roots
    }
    visiting = set()
    visited = set()

    def acyclic(node):
        if node in visiting:
            return False
        if node in visited:
            return True
        visiting.add(node)
        if any(not acyclic(parent) for parent in edges[node]):
            return False
        visiting.remove(node)
        visited.add(node)
        return True

    if any(not acyclic(node) for node in edges):
        return False
    root_candidates = []
    for candidate in roots:
        refs = {token.strip() for token in
                (candidate.in_reply_to + ' ' + candidate.references).split()
                if token.strip()}
        if not refs & ids:
            root_candidates.append(candidate)
    if root_candidates != [selected]:
        return False
    for descendant in roots:
        if descendant is selected:
            continue
        refs = {token.strip() for token in
                (descendant.in_reply_to + ' ' + descendant.references).split()
                if token.strip()}
        if selected.message_id not in refs:
            return False
    return True


def _source_root(entry, entries):
    """Resolve a source part to its exact parent Gmail message."""
    by_ref = {candidate.source_ref: candidate for candidate in entries}
    seen = set()
    current = entry
    while current and current.parent_ref:
        if current.source_ref in seen:
            return None
        seen.add(current.source_ref)
        current = by_ref.get(current.parent_ref)
    return current


def memory_sources_from_block(block):
    """Read only server-rendered SOURCE objects from the MEMORY data block."""
    found = {}
    for line in str(block or '').splitlines():
        marker = line.rfind(' SOURCE {')
        if marker < 0:
            continue
        try:
            source = json.loads(line[marker + len(' SOURCE '):])
        except (TypeError, ValueError):
            continue
        item_id = str(source.get('item_id') or '').strip()
        if item_id:
            found[item_id] = source
    return found


def bind_parsed_rows(parsed, registry, memory_sources=None,
                     require_groups=False):
    """Validate current-email citations and stamp their server-known roots."""
    by_ref = registry.by_ref
    stamps = []
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            kind = str(row.get('source_kind') or '').strip().casefold()
            if kind == 'memory':
                item_id = str(row.get('_state_item_id') or '').strip()
                expected = (memory_sources or {}).get(item_id)
                claimed = str(row.get('_source_email_id_claim')
                              or row.get('source_email_id') or '').strip()
                if not expected:
                    raise SourceBindingError('unverified memory source')
                if claimed != str(expected.get('source_email_id') or '').strip():
                    raise SourceBindingError('memory source mismatch')
                continue
            if kind == 'text':
                raise SourceBindingError('text source not offered to email writer')
            if kind != 'email':
                raise SourceBindingError('missing source_kind')
            if require_groups and not row.get('_source_grouped_input'):
                raise SourceBindingError(
                    'current email row must be inside source_groups')
            ref = str(row.get('source_ref') or '').strip()
            if not ref:
                raise SourceBindingError('missing source_ref')
            entry = by_ref.get(ref)
            if entry is None:
                raise SourceBindingError('unknown source_ref')
            evidence = row.get('source_evidence') or {}
            if not isinstance(evidence, dict):
                raise SourceBindingError('missing source evidence')
            _evidence(entry, evidence.get('identity'))
            dated = row.get('date') or row.get('deadline')
            if dated and not evidence.get('date'):
                raise SourceBindingError('missing date source evidence')
            if row.get('time') and not evidence.get('time'):
                raise SourceBindingError('missing time source evidence')
            field_refs = {}
            for field in ('date', 'time'):
                value = evidence.get(field)
                if not value:
                    continue
                field_entry = entry
                quote = value
                if isinstance(value, dict):
                    field_ref = str(value.get('source_ref') or '').strip()
                    field_entry = by_ref.get(field_ref)
                    if field_entry is None:
                        raise SourceBindingError('unknown field source_ref')
                    quote = value.get('quote')
                    field_refs[field] = field_ref
                _evidence(field_entry, quote, substantive=False)
            dated = str(row.get('date') or row.get('deadline') or '')
            if dated:
                date_quote = evidence.get('date')
                if isinstance(date_quote, dict):
                    date_quote = date_quote.get('quote')
                if _explicit_date_evidence_status(
                        date_quote, dated) == 'contradiction':
                    raise SourceBindingError(
                        'date evidence contradicts row occurrence')
            identity = _norm(evidence.get('identity'))
            matching_roots = set()
            for candidate in registry.entries:
                haystack = _norm('\n'.join((candidate.subject, candidate.body)))
                if identity in haystack:
                    matching_roots.add((candidate.mailbox_user_id,
                                        candidate.root_gmail_id))
            entry_identity = (entry.mailbox_user_id, entry.root_gmail_id)
            if matching_roots != {entry_identity}:
                roots = [candidate for candidate in registry.entries
                         if not candidate.parent_ref
                         and (candidate.mailbox_user_id,
                              candidate.root_gmail_id) in matching_roots]
                content = {(_norm(candidate.subject), _norm(candidate.body))
                           for candidate in roots}
                ancestry_proves_root = _reply_ancestry_proves_root(
                    entry, roots, registry.entries)
                if ancestry_proves_root:
                    selected_root = _source_root(entry, registry.entries)
                    field_roots = {
                        (_source_root(by_ref.get(field_ref), registry.entries)
                         if by_ref.get(field_ref) is not None else None)
                        for field_ref in field_refs.values()
                    }
                    if (selected_root is None or
                            any(root is None or
                                (root.mailbox_user_id,
                                 root.root_gmail_id) !=
                                (selected_root.mailbox_user_id,
                                 selected_root.root_gmail_id)
                                for root in field_roots)):
                        ancestry_proves_root = False
                    if ancestry_proves_root:
                        dated = str(row.get('date') or row.get('deadline') or '')
                        date_entry = (by_ref.get(field_refs.get('date'))
                                      if field_refs.get('date') else entry)
                        date_quote = evidence.get('date')
                        if isinstance(date_quote, dict):
                            date_quote = date_quote.get('quote')
                        if (date_entry is None or
                                not _date_evidence_year_matches(
                                    date_entry, date_quote, dated)):
                            ancestry_proves_root = False
                if (not ancestry_proves_root and
                        (len(content) != 1 or not roots
                         or (roots[0].mailbox_user_id,
                             roots[0].root_gmail_id) != entry_identity)):
                    row['_source_binding_reason'] = (
                        'ambiguous_source_identity')
                    raise SourceBindingError(
                        'source evidence does not identify one source')
            stamps.append((row, entry, field_refs))
    for row, entry, field_refs in stamps:
        # A prior best-effort attempt may have left a bounded diagnostic on
        # this row.  A fresh proof supersedes that transient failure reason.
        row.pop('_source_binding_reason', None)
        row['gmail_id'] = entry.root_gmail_id
        row['source_email_id'] = entry.root_gmail_id
        row['source_subject'] = entry.subject
        row['source_sender'] = entry.sender
        row['source_mailbox_user_id'] = entry.mailbox_user_id
        row['_source_binding_ref'] = entry.source_ref
        row['_source_archive_token'] = _hold_archive_snapshot({
            'source_ref': entry.source_ref,
            'source_email_id': entry.root_gmail_id,
            'source_mailbox_user_id': entry.mailbox_user_id,
            'source_subject': entry.subject, 'source_sender': entry.sender,
            'body': entry.archive_body, 'raw_html': entry.raw_html,
            'truncated': entry.truncated,
        })
        if field_refs:
            row['_source_field_refs'] = field_refs
    return parsed


def bind_parsed_rows_best_effort(parsed, registry, require_groups=False):
    """Bind independently valid email rows after a mixed citation failure.

    ``bind_parsed_rows`` is intentionally atomic: one invalid row prevents
    every stamp. The correction fallback still needs to preserve links for
    valid current-email rows, so validate each row through that same strict
    binder and leave only the failing row unbound. This never handles MEMORY
    rows, whose source identity must come from the durable store.
    """
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            if str(row.get('source_kind') or '').strip().casefold() != 'email':
                continue
            try:
                bind_parsed_rows({key: [row]}, registry,
                                 require_groups=require_groups)
            except SourceBindingError as error:
                reason = str(error)
                reason_map = {
                    'unknown source_ref': 'unknown_source_ref',
                    'missing source_ref': 'missing_source_ref',
                    'unknown field source_ref': 'unknown_field_source_ref',
                    'missing source evidence': 'missing_source_evidence',
                    'source evidence is not substantive':
                        'non_substantive_source_evidence',
                    'source evidence not found in cited source':
                        'source_evidence_not_found',
                    'missing date source evidence': 'missing_date_evidence',
                    'missing time source evidence': 'missing_time_evidence',
                    'date evidence contradicts row occurrence':
                        'date_evidence_mismatch',
                    'source evidence does not identify one source':
                        'ambiguous_source_identity',
                }
                row['_source_binding_reason'] = reason_map.get(
                    reason, 'source_binding_failed')
                continue
    return parsed


def require_restored_memory(parsed):
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if (isinstance(row, dict)
                    and row.get('source_kind') == 'memory'
                    and not (row.get('_stored_source_provenance')
                             or row.get('_stored_memory_identity'))):
                raise SourceBindingError(
                    'memory source was not restored from exact store')
    return parsed
