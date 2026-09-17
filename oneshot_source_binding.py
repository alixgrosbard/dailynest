"""Deterministic source transport for the existing one-shot editorial writer."""

from dataclasses import dataclass
from collections import OrderedDict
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
        root_ref = _ref(account_scope, gid, 'gmail', index, body)
        entries.append(SourceEntry(root_ref, gid, subject, sender, body,
                                   mailbox_user_id=source_mailbox,
                                   archive_body=archive_body, raw_html=raw_html,
                                   truncated=truncated))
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
                raw_html=raw_html, truncated=truncated))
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
                if (len(content) != 1 or not roots
                        or (roots[0].mailbox_user_id,
                            roots[0].root_gmail_id) != entry_identity):
                    raise SourceBindingError(
                        'source evidence does not identify one source')
            stamps.append((row, entry, field_refs))
    for row, entry, field_refs in stamps:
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
            except SourceBindingError:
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
