"""
Offline "shadow" study of a very conservative duplicate-to-do rule for the
nightly right-moment SMS (sms_moments.py). Connected to nothing.

The live qualifier collapses tonight's candidates with `_consolidate` (same
email, same thread, same text, word overlap >= 0.6). A shared email, a shared
thread or similar wording alone does not prove two tasks are the same task, so
this helper studies the opposite default: keep both unless every fact below is
positively verified for the pair. "Unstated" is "unknown", and unknown is
never verified. Every raw row must carry a `user_id` equal to `account_id`
to be verifiable; the live candidate queries do not select that column, so an
offline harness has to add it when it loads one family's rows.

Verified, for a merge: both are tasks; same account; same named children who
are on the family's roster; same program; same due day; same action family;
same recipient, exact document wording (only vaccine / shot / immunization and
medicine / medication are treated as one word) and delivery method; identical
numeric identifiers; no unexplained leftover wording; and the same `task_id`
on both rows. Text facets alone never merge two items, even on one thread.
The live candidate queries select no `task_id` column. An offline harness may
only fill it from proof that two stored rows are one item (for example the
permanent item links kept by `item_identity`), never from wording. Without it
a fully matching pair is only counted as a possible match
(`possible_matches_without_task_id`) and both items are kept.

Safety invariants:
  - Inert. Imported by nothing, no flag, no database, no network, no files,
    no environment. It emits nothing: `counts_line` only RETURNS a string.
  - Ownership is checked first, before anything is qualified or handed back:
    a run with a missing or foreign account stamp returns no items at all.
  - Works on deep copies. The caller's rows and items are never mutated or
    returned; a stand-down after ownership and the baseline are proven
    returns the caller's own `existing_items` object.
  - Never raises. Any error stands the helper down with `stood_down_error`.
  - The only output is a dict of anonymous integer counts keyed by the closed
    set `REASON_CODES`. No name, text, address, sender, id or exception
    message can enter `counts`.
  - It decides keep versus merge only. It never rewrites item text, and the
    live qualifier is asked about each row, never mirrored.

SUNSET: delete this module and its test file if no decision to wire or drop
it has been made after the pilot review.
"""

import copy
import re
from datetime import datetime

import sms_moments

_CORE_FIELDS = ('kind', 'priority', 'text', 'kid', 'key', 'source', 'thread',
                'sender')

_BLOCKERS = (
    'not_two_tasks', 'account_unverified',
    'child_unverified', 'child_overlap', 'child_different',
    'program_unverified', 'program_different',
    'due_day_unverified', 'due_day_different',
    'obligation_unverified', 'obligation_different',
    'document_unverified', 'document_different',
    'recipient_unverified', 'recipient_different',
    'delivery_unverified', 'delivery_different',
    'compound_unverified',
    'identifier_different', 'detail_unverified', 'detail_different',
    'task_id_unverified', 'task_id_different',
)

_DROP_LABELS = ('same_email', 'same_thread', 'same_text', 'word_overlap',
                'unclassified')

_ALWAYS_COUNTS = (
    'candidates_before_existing_rules', 'existing_kept', 'existing_dropped',
    'shadow_kept', 'shadow_merged', 'existing_dropped_shadow_agrees',
    'existing_dropped_shadow_keeps', 'existing_kept_shadow_merges',
    'possible_matches_without_task_id',
)

REASON_CODES = frozenset(
    ('stood_down_error', 'stood_down_no_account',
     'stood_down_baseline_mismatch', 'stood_down_mixed_accounts',
     'stood_down_missing_account')
    + _ALWAYS_COUNTS
    + tuple(f'existing_dropped_{label}' for label in _DROP_LABELS)
    + tuple(f'shadow_keeps_because_{b}' for b in _BLOCKERS)
    + ('shadow_keeps_because_absorber_merged_elsewhere',))


# ---------------------------------------------------------------------------
# Closed vocabularies. Longest phrases first; a matched span is blanked so a
# shorter pattern can never re-match the same words.
# ---------------------------------------------------------------------------

def _rx(pattern):
    return re.compile(pattern)


_DELIVERY_TABLE = (
    ('email', _rx(r'\b(?:by|via) e-?mail\b')),
    ('mail', _rx(r'\b(?:by mail|postmark(?:ed)?)\b')),
    ('phone', _rx(r'\b(?:by phone|call(?:s|ed|ing)?)\b')),
    ('card', _rx(r'\bcredit card\b')),
    ('cash', _rx(r'\bcash\b')),
    ('in_person', _rx(r'\b(?:in person|hard copy|paper copy|printed copy|'
                      r'backpack|folder|by hand|hand-deliver(?:ed)?)\b')),
    ('online', _rx(r'\b(?:online|electronically|portal|web ?site|the app|'
                   r'e-?sign(?:ature)?|docusign|digitally)\b')),
)

_DOCUMENT_TABLE = (
    ('immunization_record', _rx(
        r'\b(?:vaccine|vaccination|immunization|shot)s? '
        r'(?:record|history|card|certificate)s?\b')),
    ('permission_slip', _rx(r'\bpermission (?:slip|form)s?\b')),
    ('consent_form', _rx(r'\bconsent(?: form| slip)?s?\b')),
    ('medication_form', _rx(
        r'\b(?:medication|medicine) (?:authorization |administration )?'
        r'forms?\b')),
    ('physical_form', _rx(r'\b(?:physical|health|medical)(?: exam)? '
                          r'forms?\b')),
    ('emergency_form', _rx(r'\bemergency (?:contact )?(?:forms?|cards?)\b')),
    ('registration_form', _rx(r'\bregistration(?: forms?)?\b')),
    ('waiver', _rx(r'\b(?:waivers?|release forms?)\b')),
    ('allergy_plan', _rx(r'\ballergy (?:action )?plans?\b')),
    ('insurance_card', _rx(r'\binsurance cards?\b')),
    ('order_form', _rx(r'\border forms?\b')),
    ('library_book', _rx(r'\blibrary books?\b')),
    ('report_card', _rx(r'\breport cards?\b')),
    ('birth_certificate', _rx(r'\bbirth certificates?\b')),
    ('survey', _rx(r'\bsurveys?\b')),
    ('payment', _rx(r'\b(?:tuition|balance|invoices?|fees?|payments?|dues|'
                    r'deposit)\b')),
    ('form', _rx(r'\bforms?\b')),
    ('paperwork', _rx(r'\bpaperwork\b')),
    ('record', _rx(r'\brecords?\b')),
    ('slip', _rx(r'\bslips?\b')),
    ('document', _rx(r'\bdocuments?\b')),
)

# (family, pattern, delivery the verb itself implies)
_ACTION_TABLE = (
    ('register', _rx(r'\bsign(?:s|ed|ing)? up\b'), None),
    ('submit', _rx(r'\bhand(?:s|ed|ing)? in\b'), 'in_person'),
    ('submit', _rx(r'\bturn(?:s|ed|ing)? in\b'), None),
    ('submit', _rx(r'\bdrop(?:s|ped|ping)? off\b'), 'in_person'),
    ('submit', _rx(r'\b(?:bring(?:s|ing)?|brought)(?: in| back)?\b'),
     'in_person'),
    ('submit', _rx(r'\b(?:send(?:s|ing)?|sent)(?: in| back)?\b'), None),
    ('submit', _rx(r'\bsubmit(?:s|ted|ting)?\b'), None),
    ('submit', _rx(r'\breturn(?:s|ed|ing)?\b'), None),
    ('submit', _rx(r'\bupload(?:s|ed|ing)?\b'), 'online'),
    ('submit', _rx(r'\be-?mail(?:s|ed|ing)?\b'), 'email'),
    ('submit', _rx(r'\bmail(?:s|ed|ing)?\b'), 'mail'),
    ('submit', _rx(r'\bfax(?:es|ed|ing)?\b'), 'fax'),
    ('submit', _rx(r'\bdeliver(?:s|ed|ing)?\b'), None),
    ('submit', _rx(r'\bforward(?:s|ed|ing)?\b'), None),
    ('submit', _rx(r'\bprovide[sd]?\b'), None),
    ('register', _rx(r'\bregister(?:s|ed|ing)?\b'), None),
    ('register', _rx(r'\benroll(?:s|ed|ing)?\b'), None),
    ('sign', _rx(r'\bsign(?:s|ed|ing)?\b'), None),
    ('complete', _rx(r'\bfill(?:s|ed|ing)? (?:out|in)\b'), None),
    ('complete', _rx(r'\bcomplete(?:s|d)?\b|\bcompleting\b'), None),
    ('complete', _rx(r'\bupdate(?:s|d)?\b'), None),
    ('pay', _rx(r'\b(?:pay(?:s|ing)?|paid)\b'), None),
    ('rsvp', _rx(r'\brsvp(?:s|ed|ing)?\b'), None),
    ('rsvp', _rx(r'\b(?:reply|replies|replied|replying|respond(?:s|ed|ing)?|'
                 r'confirm(?:s|ed|ing)?)\b'), None),
    ('schedule', _rx(r'\bschedul(?:e|es|ed|ing)\b'), None),
    ('schedule', _rx(r'\bbook(?:s|ed|ing)?\b'), None),
    ('order', _rx(r'\border(?:s|ed|ing)?\b'), None),
    ('order', _rx(r'\b(?:buy(?:s|ing)?|bought|purchase[sd]?|'
                  r'purchasing)\b'), None),
    ('review', _rx(r'\breview(?:s|ed|ing)?\b'), None),
    ('review', _rx(r'\bread\b'), None),
)

_TRANSFER_VERBS = frozenset((
    'return returns returned returning send sends sent sending submit '
    'submits submitted submitting turn turned turning hand handed handing '
    'give gives gave giving bring brings brought bringing deliver delivers '
    'delivered delivering email emails emailed emailing e-mail e-mailed '
    'mail mails mailed mailing upload uploads uploaded uploading drop '
    'dropped dropping forward forwards forwarded forwarding take takes took '
    'taking fax faxes faxed faxing').split())

_BASE_ACTION_VERBS = frozenset((
    'sign complete fill pay update review read schedule book order buy '
    'purchase rsvp reply respond confirm register enroll return send submit '
    'bring upload deliver mail email fax forward provide turn hand drop take '
    'give').split())

_RECIPIENT_STOPS = frozenset((
    'by before via through using on in at for with and or tomorrow tonight '
    'today online asap to').split())

_RECIPIENT_LEADS = frozenset(
    'the a an your his her their our my its'.split())

_MAX_RECIPIENT_TOKENS = 6

_FILLERS = frozenset((
    'a an the to for of in on at by with from your you his her their our my '
    'its it is are be please kindly remember reminder make sure need needs '
    'needed must should have has still yet already just now asap tomorrow '
    'tonight today due before deadline will can also and s via through '
    'using').split())

_ID_KEYWORDS = (
    'form|dose|part|step|section|session|week|day|sketch|page|packet|'
    'chapter|unit|lesson|level|grade|room|group|team|bus|route|invoice|'
    'order|ticket|item|number|module|assignment|worksheet|shot|booster|'
    'installment|payment|round|phase|volume|book|option|appendix|'
    'attachment|exhibit|class|period|draft|version')
_ID_KEYWORD_RX = re.compile(
    r'\b(' + _ID_KEYWORDS + r')(?:\s+#?|#)\s*(\d+[a-z]?|[ivx]{1,4}|[a-z])'
    r'(?![a-z0-9])')
_ID_DIGIT_RX = re.compile(r'\S*\d\S*')
_ID_WORDS_RX = re.compile(
    r'\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|'
    r'eleventh|twelfth|one|two|three|four|five|six|seven|eight|nine|ten|'
    r'eleven|twelve)\b')

_DOCUMENT_SYNONYMS = (
    ('immunization', frozenset((
        'vaccine', 'vaccines', 'vaccination', 'vaccinations',
        'immunizations', 'shot', 'shots'))),
    ('medication', frozenset(('medicine',))),
)

_HONORIFIC_RX = re.compile(r'\b(ms|mr|mrs|dr|mx)\.')
_SENTENCE_SPLIT_RX = re.compile(r'[.!?;]+(?:\s+|$)')
_TOKEN_RX = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*|,")
_WORD_RX = re.compile(r'[a-z0-9]+')


# ---------------------------------------------------------------------------
# Facets
# ---------------------------------------------------------------------------

def _normalize(text):
    t = sms_moments._clean(text).lower()
    t = t.replace('\u2019', "'").replace('\u2018', "'")
    return re.sub(r"'s\b", '', t)


def _consume(table, work):
    """Matches of each (key, pattern, ...) row, blanking spans as it goes."""
    found = []
    for row in table:
        key, rx = row[0], row[1]
        for m in rx.finditer(work):
            found.append((key, row[2] if len(row) > 2 else None,
                          m.group(0)))
        work = rx.sub(lambda m: ' ' * len(m.group(0)), work)
    return found, work


def _recipients(norm):
    out = set()
    text = _HONORIFIC_RX.sub(r'\1', norm)
    for sentence in _SENTENCE_SPLIT_RX.split(text):
        toks = _TOKEN_RX.findall(sentence)
        for i, tok in enumerate(toks):
            if tok not in _TRANSFER_VERBS:
                continue
            try:
                j = toks.index('to', i + 1)
            except ValueError:
                continue
            k = j + 1
            while k < len(toks) and toks[k] in _RECIPIENT_LEADS:
                k += 1
            if k < len(toks) and toks[k] in _BASE_ACTION_VERBS:
                continue
            got = []
            while (k < len(toks) and len(got) < _MAX_RECIPIENT_TOKENS
                   and toks[k] != ',' and toks[k] not in _RECIPIENT_STOPS):
                got.append(toks[k])
                k += 1
            if got:
                out.add(' '.join(got))
    return out


def _identifier_words(norm):
    """Every word that belongs to an extracted identifier, so identical
    identifiers never count as unexplained leftover wording."""
    words = set()
    for m in _ID_KEYWORD_RX.finditer(norm):
        words.update(_WORD_RX.findall(m.group(0)))
    for m in _ID_DIGIT_RX.finditer(norm):
        words.update(_WORD_RX.findall(m.group(0)))
    for m in _ID_WORDS_RX.finditer(norm):
        words.add(m.group(1))
    return words


def _identifiers(norm):
    out = set()
    for m in _ID_KEYWORD_RX.finditer(norm):
        out.add(f'kw:{m.group(1)}:{m.group(2)}')
    for m in _ID_DIGIT_RX.finditer(norm):
        tok = m.group(0).strip('.,;:!?()[]"\'')
        if tok:
            out.add(f'n:{tok}')
    for m in _ID_WORDS_RX.finditer(norm):
        out.add(f'w:{m.group(1)}')
    return out


def _document_value(key, matched):
    """Category plus the exact matched wording, so nothing inside a category
    is collapsed. Only the narrow synonym map above is applied."""
    words = []
    for word in matched.split():
        for target, variants in _DOCUMENT_SYNONYMS:
            if word in variants:
                word = target
                break
        words.append(word)
    return f'{key}:' + ' '.join(words)


def _due_day(row):
    day = sms_moments._ts_str(row.get('deadline'))[:10]
    try:
        datetime.strptime(day, '%Y-%m-%d')
    except (TypeError, ValueError):
        return ''
    return day


def _roster(children):
    names = set()
    for c in children or []:
        if not isinstance(c, dict):
            continue
        words = str(c.get('name') or '').strip().lower().split()
        if words:
            names.add(words[0])
    return frozenset(names)


def _program_names(item, registered):
    sender = item.get('sender') or ''
    names = []
    live = (sms_moments._program_from_registered(sender, registered)
            or sms_moments._program_from_display_name(sender))
    if live:
        names.append(live)
    text = item.get('text') or ''
    for prog in registered:
        if sms_moments._text_names_program(prog, text) and prog not in names:
            names.append(prog)
    return names


def _facets(item, row, roster, registered):
    """Everything the pair rule needs from one candidate. Non-tasks carry
    only their kind and account."""
    facets = {
        'kind': item.get('kind'),
        'user_id': str(row.get('user_id') or '').strip(),
        'task_id': str(row.get('task_id') or '').strip(),
        'kids': frozenset(), 'child_ok': False,
        'programs': frozenset(), 'due': '',
        'families': frozenset(), 'documents': frozenset(),
        'recipients': frozenset(), 'delivery': frozenset(),
        'identifiers': frozenset(), 'leftover': frozenset(),
    }
    if item.get('kind') != 'form_due':
        return facets

    text = item.get('text') or ''
    norm = _normalize(text)
    words = set(_WORD_RX.findall(norm))

    kids = frozenset(sms_moments._kid_set(item.get('kid')))
    facets['kids'] = kids
    facets['child_ok'] = bool(
        kids and roster and kids <= roster and not ((words & roster) - kids))

    prog_names = _program_names(item, registered)
    facets['programs'] = frozenset(
        sms_moments._squash(p) for p in prog_names
        if sms_moments._squash(p))
    facets['due'] = _due_day(row)

    deliveries, work = _consume(_DELIVERY_TABLE, norm)
    docs, work = _consume(_DOCUMENT_TABLE, work)
    actions, work = _consume(_ACTION_TABLE, work)
    delivery = {d for d, _, _ in deliveries}
    delivery.update(implied for _, implied, _ in actions if implied)
    facets['delivery'] = frozenset(delivery)
    facets['documents'] = frozenset(
        _document_value(d, matched) for d, _, matched in docs)
    facets['families'] = frozenset(f for f, _, _ in actions)

    recipients = _recipients(norm)
    facets['recipients'] = frozenset(recipients)
    facets['identifiers'] = frozenset(_identifiers(norm))

    explained = _identifier_words(norm)
    for r in recipients:
        explained.update(_WORD_RX.findall(r))
    for name in list(kids) + list(roster):
        explained.update(_WORD_RX.findall(name))
    for prog in prog_names:
        explained.update(_WORD_RX.findall(prog.lower()))
    facets['leftover'] = frozenset(
        set(_WORD_RX.findall(work)) - explained - _FILLERS)
    return facets


# A bag of facet values cannot say which action or method goes with which
# document, so two or more multi-valued facets on one side are unverifiable.
_COMPOUND_FACETS = ('families', 'documents', 'recipients', 'delivery')


def _set_blocker(a, b, name, out):
    if not a or not b:
        out.append(f'{name}_unverified')
    elif a != b:
        out.append(f'{name}_different')


def _blockers(fa, fb, acct):
    """Every reason the pair may not merge, in a fixed order. Empty means
    every required fact is positively verified."""
    if fa.get('kind') != 'form_due' or fb.get('kind') != 'form_due':
        return ['not_two_tasks']
    out = []
    acct = str(acct or '').strip()
    if any(not f.get('user_id') or f.get('user_id') != acct
           for f in (fa, fb)):
        out.append('account_unverified')

    if not (fa['child_ok'] and fb['child_ok']):
        out.append('child_unverified')
    elif fa['kids'] != fb['kids']:
        out.append('child_overlap' if fa['kids'] & fb['kids']
                   else 'child_different')

    _set_blocker(fa['programs'], fb['programs'], 'program', out)
    _set_blocker({fa['due']} - {''}, {fb['due']} - {''}, 'due_day', out)
    _set_blocker(fa['families'], fb['families'], 'obligation', out)
    _set_blocker(fa['documents'], fb['documents'], 'document', out)
    _set_blocker(fa['recipients'], fb['recipients'], 'recipient', out)
    _set_blocker(fa['delivery'], fb['delivery'], 'delivery', out)
    if any(sum(len(f[name]) > 1 for name in _COMPOUND_FACETS) >= 2
           for f in (fa, fb)):
        out.append('compound_unverified')
    if fa['identifiers'] != fb['identifiers']:
        out.append('identifier_different')
    # Any unexplained leftover word on either side blocks. Differing leftover
    # sets are `detail_different`; equal, non-empty ones are the same words
    # the vocabulary does not understand: `detail_unverified`.
    if fa['leftover'] != fb['leftover']:
        out.append('detail_different')
    elif fa['leftover']:
        out.append('detail_unverified')
    if not fa.get('task_id') or not fb.get('task_id'):
        out.append('task_id_unverified')
    elif fa['task_id'] != fb['task_id']:
        out.append('task_id_different')
    return out


# ---------------------------------------------------------------------------
# Replaying the existing rules and the shadow rule
# ---------------------------------------------------------------------------

def _live_qualify(events, actions, last_digest_sent_at):
    return sms_moments.qualify_items(events, actions, last_digest_sent_at)


def _live_consolidate(items):
    return sms_moments._consolidate(items)


def _candidates(events, actions, last_digest_sent_at):
    """(item, raw row) before the existing collapse. The live qualifier is
    asked about one row at a time, so nothing is re-implemented here."""
    pairs = []
    singles = [([], [row], row) for row in actions]
    singles += [([row], [], row) for row in events]
    for ev_part, ac_part, row in singles:
        got = _live_qualify(copy.deepcopy(ev_part), copy.deepcopy(ac_part),
                            last_digest_sent_at)
        if len(got) > 1:
            raise ValueError('one row produced several items')
        if got:
            pairs.append((got[0], row))
    pairs.sort(key=lambda p: p[0]['priority'])
    return pairs


def _replay_existing(items):
    """(survivor indexes, {dropped index: absorber index}) by asking the live
    `_consolidate` about each candidate against each earlier survivor."""
    survivors, absorbed = [], {}
    for idx, item in enumerate(items):
        for s in survivors:
            if len(_live_consolidate([copy.deepcopy(items[s]),
                                      copy.deepcopy(item)])) == 1:
                absorbed[idx] = s
                break
        else:
            survivors.append(idx)
    return survivors, absorbed


def _drop_label(absorber, item):
    """Which existing rule fired, in `_consolidate`'s own order. Label only;
    the decision itself always comes from the live function."""
    src = item.get('source') or ''
    if src and src == (absorber.get('source') or ''):
        return 'same_email'
    thread = item.get('thread') or ''
    if thread and thread == (absorber.get('thread') or ''):
        return 'same_thread'
    if (sms_moments._clean(item.get('text')).lower()
            == sms_moments._clean(absorber.get('text')).lower()):
        return 'same_text'
    words = sms_moments._content_words(item.get('text'))
    other = sms_moments._content_words(absorber.get('text'))
    smaller = min(len(words), len(other)) or 1
    if len(words & other) / smaller >= 0.6:
        return 'word_overlap'
    return 'unclassified'


def _replay_shadow(facets, acct):
    survivors, merged = [], {}
    for idx, fa in enumerate(facets):
        for s in survivors:
            if not _blockers(facets[s], fa, acct):
                merged[idx] = s
                break
        else:
            survivors.append(idx)
    return survivors, merged


def _core(items):
    return [{k: i.get(k) for k in _CORE_FIELDS} for i in items]


def _stand_down(fallback, code):
    return {'stood_down': True,
            'items': fallback if fallback is not None else [],
            'counts': {code: 1}}


def _ownership_problem(acct, ev, ac, kids):
    """Stand-down code if any row is not provably the account's own."""
    stamps = [str(row.get('user_id') or '').strip() for row in ev + ac]
    if any(uid and uid != acct for uid in stamps):
        return 'stood_down_mixed_accounts'
    for child in kids if isinstance(kids, (list, tuple)) else []:
        if not isinstance(child, dict):
            continue
        uid = str(child.get('user_id') or '').strip()
        if uid and uid != acct:
            return 'stood_down_mixed_accounts'
    if any(not uid for uid in stamps):
        return 'stood_down_missing_account'
    return None


def shadow_compare(account_id, events, actions, last_digest_sent_at,
                   children=None, existing_items=None):
    """Never raises. Returns {'stood_down': bool, 'items': list,
    'counts': dict}. Items are the shadow rule's survivors (copies) on
    success. Ownership is proven first; until then nothing is handed back, so
    a missing or foreign account stamp returns no items. After that, a
    stand-down returns the existing rules' own answer."""
    fallback = []
    try:
        acct = str(account_id or '').strip()
        if not acct:
            return _stand_down(fallback, 'stood_down_no_account')

        ev = copy.deepcopy(list(events or []))
        ac = copy.deepcopy(list(actions or []))
        kids = copy.deepcopy(children)

        problem = _ownership_problem(acct, ev, ac, kids)
        if problem:
            return _stand_down(fallback, problem)

        baseline = _live_qualify(copy.deepcopy(ev), copy.deepcopy(ac),
                                 last_digest_sent_at)
        if existing_items is None:
            fallback = baseline
        elif _core(existing_items) == _core(baseline):
            fallback = existing_items
        else:
            return _stand_down(baseline, 'stood_down_baseline_mismatch')

        pairs = _candidates(ev, ac, last_digest_sent_at)
        items = [p[0] for p in pairs]
        ex_survivors, ex_absorbed = _replay_existing(items)
        if [items[i] for i in ex_survivors] != baseline:
            return _stand_down(fallback, 'stood_down_baseline_mismatch')

        roster = _roster(kids)
        registered = sms_moments._registered_programs(kids)
        facets = [_facets(item, row, roster, registered)
                  for item, row in pairs]
        sh_survivors, sh_merged = _replay_shadow(facets, acct)

        counts = {name: 0 for name in _ALWAYS_COUNTS}

        def bump(key, n=1):
            counts[key] = counts.get(key, 0) + n

        counts['candidates_before_existing_rules'] = len(items)
        counts['existing_kept'] = len(ex_survivors)
        counts['existing_dropped'] = len(ex_absorbed)
        counts['shadow_kept'] = len(sh_survivors)
        counts['shadow_merged'] = len(sh_merged)

        for idx, absorber in ex_absorbed.items():
            bump('existing_dropped_'
                 + _drop_label(items[absorber], items[idx]))
            if idx in sh_merged:
                bump('existing_dropped_shadow_agrees')
                continue
            bump('existing_dropped_shadow_keeps')
            why = _blockers(facets[absorber], facets[idx], acct)
            if not why:
                bump('shadow_keeps_because_absorber_merged_elsewhere')
            for code in why:
                bump(f'shadow_keeps_because_{code}')
        for idx in sh_merged:
            if idx not in ex_absorbed:
                bump('existing_kept_shadow_merges')
        for idx in range(len(facets)):
            if idx in sh_merged:
                continue
            for s in sh_survivors:
                if s < idx and _blockers(
                        facets[s], facets[idx], acct) == ['task_id_unverified']:
                    bump('possible_matches_without_task_id')
                    break

        if not set(counts) <= REASON_CODES:
            return _stand_down(fallback, 'stood_down_error')
        return {'stood_down': False,
                'items': [copy.deepcopy(items[i]) for i in sh_survivors],
                'counts': counts}
    except Exception:  # noqa: BLE001 - the helper must never raise
        try:
            return _stand_down(fallback, 'stood_down_error')
        except Exception:  # noqa: BLE001
            return {'stood_down': True, 'items': [],
                    'counts': {'stood_down_error': 1}}


def counts_line(counts):
    """The only loggable output. Keys outside REASON_CODES and values that
    are not plain ints (bool included) are dropped."""
    try:
        pairs = sorted(
            (k, v) for k, v in dict(counts).items()
            if isinstance(k, str) and k in REASON_CODES and type(v) is int)
        return '[sms-dup-shadow]' + ''.join(f' {k}={v}' for k, v in pairs)
    except Exception:  # noqa: BLE001
        return '[sms-dup-shadow]'
