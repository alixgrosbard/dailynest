"""B6 / T3 — grader/parser text parity (2026-07-29).

The sim's grader used to read a head-only body[:6000] slice while the parser
read up to 12k compacted head+tail (30k for camp/attachment bodies). Two
distortions followed: the grader named fewer ideal items than the parser could
see (recall inflated), and a parser-recovered late event living past char 6000
looked hallucinated to the grader (mis-graded EXTRA_ITEM / MISSED_EVENT).

The fix extracts the parser's compaction+truncation into ONE shared helper
(ClaudeParser.prepare_email_body_for_prompt) that both the parser's main
prompt and the sim's grade entries call, adds a per-email `truncated` flag +
both text lengths to the grade entries and graded_emails rows, and teaches the
grader prompt that a truncated email must never be scored clean without a
TRUNCATED BODY note.

All network-free: the parser helper is pure python, and the run-level tests
inject every Gmail/AI seam.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sim_september
from claude_parser import ClaudeParser
from database import Database


def _make_parser():
    # ANTHROPIC_API_KEY is a dummy in the test env; the client is never called
    # (compaction/truncation is pure python).
    return ClaudeParser(model='claude-sonnet-4-6')


def _long_body(n_lines=700, sentinel_line=None, sentinel_at=None):
    """A newsletter-like body that survives compaction unchanged (no long
    URLs, no whitespace runs), long enough to trip the 12k cap."""
    lines = [f"School news item number {i:04d} for families." for i in range(n_lines)]
    if sentinel_line is not None and sentinel_at is not None:
        lines.insert(sentinel_at, sentinel_line)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# (1) Byte parity: the prompt's body section is EXACTLY what the shared
#     helper returns, for every body shape.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('body', [
    'Picture day is September 12 for all grades.',            # short
    _long_body(700),                                          # ~30k > 12k cap
    '--- LINKED CAMP CONTENT ---\n' + _long_body(420),        # camp ~18k < 30k
    '--- PDF ATTACHMENT TEXT ---\n' + _long_body(420),        # attachment < 30k
    '--- LINKED CAMP CONTENT ---\n' + _long_body(800),        # camp ~34k > 30k
])
def test_prompt_body_is_byte_identical_to_shared_helper(body):
    p = _make_parser()
    email = {'id': 'm1', 'sender': 's@school.org', 'subject': 'News',
             'date': '', 'body': body}
    prepared, _truncated = p.prepare_email_body_for_prompt(email)
    formatted = p._format_emails_for_prompt([email])
    # The prompt carries the prepared text byte-for-byte (it sits between the
    # SENT DATE line and the END EMAIL marker; substring identity over the
    # full prepared text is the parity claim).
    assert prepared in formatted
    # And nothing but the prepared text: the raw body's cut middle must not
    # sneak in when truncation fired.
    if _truncated:
        assert '[middle truncated; tail preserved]' in formatted


def test_helper_output_matches_previous_inline_algorithm_long_body():
    """Pin the truncation math itself (head 40%, tail = cap - head - 64,
    marker in between) so the refactor is provably the same algorithm."""
    p = _make_parser()
    body = _long_body(700)
    email = {'body': body}
    prepared, truncated = p.prepare_email_body_for_prompt(email)
    compacted = p._compact_body(body)
    assert truncated is True
    cap = p.max_body_length
    head = int(cap * 0.4)
    tail = cap - head - 64
    expected = (compacted[:head]
                + "\n... [middle truncated; tail preserved] ...\n"
                + compacted[-tail:])
    assert prepared == expected


# ---------------------------------------------------------------------------
# (2) Truncated flag correctness across the cap variants.
# ---------------------------------------------------------------------------
def test_truncated_flag_correctness():
    p = _make_parser()
    short = {'body': 'A short note about pickup.'}
    long_plain = {'body': _long_body(700)}                    # ~30k > 12k
    camp_mid = {'body': '--- LINKED CAMP CONTENT ---\n' + _long_body(420)}   # ~18k < 30k
    attach_mid = {'body': '--- DOCX ATTACHMENT ---\n' + _long_body(420)}
    camp_huge = {'body': '--- LINKED CAMP CONTENT ---\n' + _long_body(800)}  # ~34k > 30k

    assert p.prepare_email_body_for_prompt(short)[1] is False
    assert p.prepare_email_body_for_prompt(long_plain)[1] is True
    # Camp/attachment bodies get the 30k cap: mid-size stays WHOLE.
    text, flag = p.prepare_email_body_for_prompt(camp_mid)
    assert flag is False and '[middle truncated' not in text
    assert p.prepare_email_body_for_prompt(attach_mid)[1] is False
    assert p.prepare_email_body_for_prompt(camp_huge)[1] is True


def test_missing_body_falls_back_to_snippet_like_the_parser_always_did():
    p = _make_parser()
    text, truncated = p.prepare_email_body_for_prompt(
        {'snippet': 'Bake sale Friday'})
    assert text == 'Bake sale Friday'
    assert truncated is False


# ---------------------------------------------------------------------------
# (3) _default_grade_batch: no more [:6000]; text past the old slice reaches
#     the grader, and truncated entries are labelled in the prompt.
# ---------------------------------------------------------------------------
class _FakeResp:
    class _Block:
        text = '{"emails": []}'
    content = [_Block()]


class _CapturingClient:
    def __init__(self):
        self.captured_kwargs = None

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.captured_kwargs = kwargs
            return _FakeResp()

    @property
    def messages(self):
        return _CapturingClient._Messages(self)


def test_grade_prompt_carries_text_past_the_old_6000_slice():
    sentinel = 'Fall Harvest Festival on October 9 at the big field.'
    body = ('x' * 7000) + '\n' + sentinel  # sentinel starts past char 6000
    assert sentinel not in body[:6000]     # the OLD slice would have cut it
    client = _CapturingClient()
    sim_september._default_grade_batch(
        [{'subject': 'News', 'sender': 's@school.org', 'body': body,
          'truncated': False, 'extracted': {}}],
        'claude-sonnet-4-6', client=client, temperature=0.0)
    prompt = client.captured_kwargs['messages'][0]['content']
    assert sentinel in prompt


def test_grade_prompt_labels_truncated_entries():
    client = _CapturingClient()
    sim_september._default_grade_batch(
        [{'subject': 'A', 'sender': 's', 'body': 'short a',
          'truncated': True, 'extracted': {}},
         {'subject': 'B', 'sender': 's', 'body': 'short b',
          'truncated': False, 'extracted': {}}],
        'claude-sonnet-4-6', client=client, temperature=0.0)
    prompt = client.captured_kwargs['messages'][0]['content']
    # Count only within the entries section — the _GRADE_SYSTEM rule text
    # also mentions the label once when describing it.
    entries_section = prompt.split('=== EMAIL 1 ===', 1)[1]
    assert entries_section.count('Body (TRUNCATED:') == 1


def test_grade_system_prompt_has_the_truncated_body_rule():
    # The grader must not score a truncated email OK without noting it.
    assert 'TRUNCATED BODY' in sim_september._GRADE_SYSTEM
    assert 'TRUNCATED BODY:' in sim_september._GRADE_SYSTEM


# ---------------------------------------------------------------------------
# Run-level fixtures (pattern mirrors test_september_sim.py).
# ---------------------------------------------------------------------------
@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.add_child(uid, name='Jack', school='Dalton School', grade=3)
    db.add_watched_sender(uid, 'newsletter@dalton.org', label='Dalton')
    return db, uid


_SENTINEL = 'Fall Harvest Festival is Thursday October 9 at the big field.'
# Sentinel near the END of a >12k body: lives in the preserved TAIL after
# truncation, but past char 6000 so the OLD grader slice never saw it.
_LONG_BODY = _long_body(700, sentinel_line=_SENTINEL, sentinel_at=690)

_META = [
    {'id': 'm1', 'sender': 'newsletter@dalton.org',
     'subject': 'October newsletter', 'snippet': 'news', 'date': ''},
    {'id': 'm2', 'sender': 'newsletter@dalton.org',
     'subject': 'Quick reminder', 'snippet': 'reminder', 'date': ''},
]
_FULL = {
    'm1': {'id': 'm1', 'sender': 'newsletter@dalton.org',
           'subject': 'October newsletter', 'date': '', 'body': _LONG_BODY},
    'm2': {'id': 'm2', 'sender': 'newsletter@dalton.org',
           'subject': 'Quick reminder', 'date': '',
           'body': 'Picture day is September 12.'},
}


def _fake_fetch_metadata(query, cap):
    return list(_META)[:cap]


def _fake_fetch_full(scanner, ids):
    return [_FULL[i] for i in ids if i in _FULL]


def _fake_classify(scanner, meta):
    auto, verdicts = [], {}
    for m in meta:
        auto.append(m['id'])
        verdicts[m['id']] = ('captured', 'school_token', None,
                             m.get('sender'), m.get('subject'))
    return auto, [], verdicts


def _fake_parse_recovers_late_event(parser, chunk):
    """The parser DOES see the tail (head+tail truncation), so it recovers the
    late sentinel event. Mirrors the real pipeline's behavior on this fixture."""
    events = []
    for i, em in enumerate(chunk, 1):
        prepared, _t = parser.prepare_email_body_for_prompt(em)
        if 'Fall Harvest Festival' in prepared:
            events.append({'title': 'Fall Harvest Festival',
                           'date': '2025-10-09', 'child': '',
                           'source_email_num': i,
                           'source_subject': em.get('subject')})
    return {'events': events, 'action_items': []}


def _grader_that_sees_only_entry_body(record):
    """A grader model stand-in that can ONLY reason over the entry body it is
    given (exactly like the real LLM). If the late event text is visible it
    grades the extraction OK; if it is NOT visible, the extracted item looks
    hallucinated (EXTRA_ITEM) and the ideal list omits it — the pre-fix
    failure mode."""
    def _grade(entries, model):
        record.extend(entries)
        emails = []
        for i, e in enumerate(entries, 1):
            body = e.get('body') or ''
            extracted_events = (e.get('extracted') or {}).get('events') or []
            if 'Fall Harvest Festival' in body:
                ideal = [{'title': 'Fall Harvest Festival',
                          'date': '2025-10-09', 'kid': ''}]
                findings = [{'class': 'OK', 'detail': 'extracted correctly'}]
            elif extracted_events:
                ideal = []
                findings = [{'class': 'EXTRA_ITEM',
                             'detail': 'item not present in the email text'}]
            else:
                ideal = []
                findings = [{'class': 'OK', 'detail': 'correctly empty'}]
            emails.append({'email_index': i, 'ideal_events': ideal,
                           'ideal_tasks': [], 'findings': findings})
        return {'emails': emails}
    return _grade


def _run(db, uid, tmp_path, grade_batch):
    return sim_september.run_september_sim(
        user_id=uid, start_date='2025-08-15', end_date='2025-10-01',
        real_db=db,
        fetch_metadata=_fake_fetch_metadata,
        fetch_full=_fake_fetch_full,
        classify_fn=_fake_classify,
        parse_fn=_fake_parse_recovers_late_event,
        grade_batch=grade_batch,
        shadow_dir=str(tmp_path / 'shadow'),
    )


# ---------------------------------------------------------------------------
# (4) Run-level parity: the grade entries carry EXACTLY the parser's
#     post-compaction text + the truncated flag + both lengths.
# ---------------------------------------------------------------------------
def test_grade_entries_carry_parser_text_flag_and_lengths(real_db, tmp_path):
    db, uid = real_db
    seen = []
    result = _run(db, uid, tmp_path, _grader_that_sees_only_entry_body(seen))

    by_id = {e['id']: e for e in seen}
    assert set(by_id) == {'m1', 'm2'}

    ref = _make_parser()  # same default caps as the sim's parser
    for gid in ('m1', 'm2'):
        expected_text, expected_trunc = ref.prepare_email_body_for_prompt(
            _FULL[gid])
        entry = by_id[gid]
        assert entry['body'] == expected_text          # byte-for-byte
        assert entry['truncated'] is expected_trunc
        assert entry['body_chars_raw'] == len(_FULL[gid]['body'])
        assert entry['body_chars_graded'] == len(expected_text)

    # The long newsletter WAS truncated; the short one was not.
    assert by_id['m1']['truncated'] is True
    assert by_id['m2']['truncated'] is False

    # graded_emails rows in the report carry the same provenance.
    graded = {g['id']: g for g in result['graded_emails']}
    assert graded['m1']['truncated'] is True
    assert graded['m2']['truncated'] is False
    for gid in ('m1', 'm2'):
        assert graded[gid]['body_chars_raw'] == len(_FULL[gid]['body'])
        assert graded[gid]['body_chars_graded'] > 0
    assert result['summary']['graded_bodies_truncated'] == 1


# ---------------------------------------------------------------------------
# (5) The headline fix: a parser-recovered LATE event in a long body is graded
#     OK, not EXTRA_ITEM / MISSED_EVENT, because the grader now sees the same
#     tail-preserving text the parser saw.
# ---------------------------------------------------------------------------
def test_late_event_in_long_body_not_misgraded(real_db, tmp_path):
    db, uid = real_db
    # Preconditions that make this a real regression test: the sentinel
    # survives the parser's head+tail truncation but was invisible to the old
    # head-only [:6000] grader slice.
    ref = _make_parser()
    prepared, truncated = ref.prepare_email_body_for_prompt(_FULL['m1'])
    assert truncated is True
    assert _SENTINEL in prepared
    assert _SENTINEL not in (_FULL['m1']['body'])[:6000]

    seen = []
    result = _run(db, uid, tmp_path, _grader_that_sees_only_entry_body(seen))
    by_class = result['summary']['by_class']
    assert by_class['EXTRA_ITEM'] == 0
    assert by_class['MISSED_EVENT'] == 0
    assert result['summary']['hit_rate_v2'] == 1.0
