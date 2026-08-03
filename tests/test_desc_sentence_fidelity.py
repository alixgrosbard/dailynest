"""DESC_SENTENCE_FIDELITY — two silent content-loss defects on the digest's
description/detail line, one root cause.

THE ROOT CAUSE (`digest_sender._v2_why_subtitle`, one line):

    _sents = [s.strip() for s in _re.split(r'(?<=[.!?])\\s+', desc)
              if len(s.strip()) >= 25]

DEFECT 1 — SENTENCES UNDER 25 CHARACTERS WERE DELETED. In school mail the short
sentence is the most actionable content there is: "Uniform required."
"Cash only." "Wear school t-shirt." "No nut products." "Bring $5."
"Rain or shine." Measured end-to-end before any change:

    "Order forms due at drop-off. Uniform required."
        -> renders "Order forms due at drop-off."          ("Uniform required" GONE)
    "Permission slip and bagged lunch required. Wear school t-shirt."
        -> renders "Permission slip and bagged lunch required."

The reason nobody reported it: a description that is ONLY a short sentence
SURVIVES (the `_sents[0] if _sents else desc` fallback catches the empty list).
The loss happens only when a short sentence is PAIRED with a longer one — the
short one vanishes and the long one renders alone, so the row looks complete.
No ellipsis, no gap, no signal.

DEFECT 2 — "Ms." / "Dr." / "Mr." / "Mrs." / "St." STRIPPED OFF NAMES. The same
splitter breaks after "Ms." because the next character is a capital; the 3-char
remnant then fails the length test and is dropped:

    "7:00 PM. Ms. Alvarez will cover the year in math and reading."
        -> renders "Alvarez will cover the year in math and reading."

Found in the wild too: a real prod description rendered "Sybille Bruun will lead
a workshop..." from a source that said "Dr. Ben Lovett and Dr. Sybille Bruun...".
The sibling splitter in `_split_camp_logistics` already guards a related case
with a `(?=[A-Z0-9])` opener lookahead ("79th St. & Columbus"), but that only
helps when the FOLLOWING word is lowercase, so it never saved "Ms. Alvarez" —
it has the same bug.

THE RULE IMPLEMENTED (one sentence): a description sentence is never dropped
for being SHORT — it is dropped only by the 180-char cap, which says so with an
ellipsis — and what may LEAD the line is decided by SHAPE (does the chunk close
with a terminal stop?) after an abbreviation-aware split, never by length.

Three moving parts, all in the show-more direction:
  - ONE shared splitter, `description_hygiene.split_sentences`, which treats an
    abbreviation-period (titles, street types, single-letter initials) as a
    non-boundary. `_split_camp_logistics` uses the same one under the flag.
  - `description_hygiene.is_sentence_shaped` replaces the `>= 25` floor. Its
    ONLY job is to stop a trailing fragment from being hoisted to the front; a
    fragment is never deleted.
  - the actionable sentence still LEADS, but the remaining sentences follow it
    instead of being discarded.

Flag: DESC_SENTENCE_FIDELITY (default OFF, read at call time). OFF is
byte-identical — every OFF assertion below pins the DEFECT, on purpose, so the
flag boundary is real and the rollback is provably inert.
"""
import os
import re
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from description_hygiene import is_sentence_shaped, split_sentences  # noqa: E402
from digest_sender import DigestSender, _split_camp_logistics  # noqa: E402

FLAG = 'DESC_SENTENCE_FIDELITY'


@pytest.fixture(autouse=True)
def _clean_flag():
    saved = os.environ.get(FLAG)
    os.environ.pop(FLAG, None)
    yield
    if saved is None:
        os.environ.pop(FLAG, None)
    else:
        os.environ[FLAG] = saved


def _on():
    os.environ[FLAG] = '1'


def _text(title, desc):
    """The visible text of the rendered description line."""
    html = DigestSender._v2_why_subtitle({'title': title, 'description': desc})
    txt = re.sub(r'<[^>]+>', '', html)
    for a, b in (('&#x27;', "'"), ('&amp;', '&'), ('&quot;', '"'),
                 ('&nbsp;', ' ')):
        txt = txt.replace(a, b)
    return txt.strip()


# ---------------------------------------------------------------------------
# DEFECT 1 — the paired short sentence. Every specimen, both flag states.
# ---------------------------------------------------------------------------

# (title, description, the short sentence that was disappearing)
PAIRED_SPECIMENS = [
    ('Picture Day',
     'Order forms due at drop-off. Uniform required.',
     'Uniform required.'),
    ('Field Trip to the Bronx Zoo',
     'Permission slip and bagged lunch required. Wear school t-shirt.',
     'Wear school t-shirt.'),
    ('Class contribution',
     'Please send in your contribution Friday morning. Cash only.',
     'Cash only.'),
    ('Soccer practice',
     'Practice moves to the turf field behind the middle school. Wear cleats.',
     'Wear cleats.'),
    ('Bake sale',
     'Bring a dozen items to the front lobby before homeroom on Friday. '
     'No nut products.',
     'No nut products.'),
    ('Spirit week',
     'Monday is crazy hair day for the whole lower school. Pajama day.',
     'Pajama day.'),
    ('Clinic visit',
     'The nurse will be in the gym all morning for flu shots. Masks required.',
     'Masks required.'),
    ('Swim lesson',
     'Lessons start at the community pool on the first Tuesday. '
     'Bring a towel.',
     'Bring a towel.'),
    ('Book fair',
     'The book fair runs all week in the library during lunch periods. '
     'Bring $5.',
     'Bring $5.'),
    ('Class party',
     'The party is in the fourth grade classroom right after lunch. '
     'No siblings.',
     'No siblings.'),
    ('Fall festival',
     'The festival is on the front lawn Saturday from ten to two. '
     'Rain or shine.',
     'Rain or shine.'),
]


@pytest.mark.parametrize('title,desc,short', PAIRED_SPECIMENS)
def test_off_pins_the_defect_short_sentence_silently_deleted(title, desc, short):
    """FLAG OFF = today's bytes. The short sentence is absent, the long one
    renders alone, and nothing in the output says anything was removed."""
    out = _text(title, desc)
    assert short not in out, out
    assert out.rstrip('…').strip() in desc      # a clean-looking, complete row
    assert '…' not in out                       # no truncation signal either


@pytest.mark.parametrize('title,desc,short', PAIRED_SPECIMENS)
def test_on_recovers_the_paired_short_sentence(title, desc, short):
    _on()
    out = _text(title, desc)
    assert short in out, out


@pytest.mark.parametrize('title,desc,short', PAIRED_SPECIMENS)
def test_on_keeps_the_long_sentence_too(title, desc, short):
    """Show-more only: the fix must never trade one sentence for the other."""
    _on()
    out = _text(title, desc)
    long_sentence = desc.replace(short, '').strip()
    assert long_sentence in out, out


def test_the_silent_shape_short_sentence_alone_always_survived(_ignore=None):
    """This is WHY the defect went unreported for so long, and it must keep
    holding: a description that is ONLY a short sentence renders fine in BOTH
    states (the `_sents[0] if _sents else desc` fallback). So the bug was
    invisible except in the paired case above."""
    for desc in ('Wear cleats.', 'Cash only.', 'No nut products.',
                 'Rain or shine.', 'Bring $5.'):
        assert _text('Practice', desc) == desc
        _on()
        assert _text('Practice', desc) == desc
        os.environ.pop(FLAG, None)


def test_on_does_not_invent_or_reword_anything():
    """Every rendered token comes from the source description, verbatim."""
    _on()
    for title, desc, _short in PAIRED_SPECIMENS:
        out = _text(title, desc).rstrip('…').strip()
        for word in out.split():
            assert word in desc, (word, out)


# ---------------------------------------------------------------------------
# DEFECT 2 — honorifics and street abbreviations
# ---------------------------------------------------------------------------

HONORIFICS = [
    ('Ms.', '7:00 PM. Ms. Alvarez will cover the year in math and reading.',
     'Ms. Alvarez'),
    ('Dr.', 'Screenings are Thursday. Dr. Patel will be on campus all morning.',
     'Dr. Patel'),
    ('Mr.', 'Auditions run all week. Mr. Okonkwo posts the cast list Friday.',
     'Mr. Okonkwo'),
    ('Mrs.', 'Conferences open Monday. Mrs. Whitfield has the sign-up sheet.',
     'Mrs. Whitfield'),
    ('St.', 'Meet the group by the school bus. St. Agnes hosts the meet.',
     'St. Agnes'),
]


@pytest.mark.parametrize('abbrev,desc,name', HONORIFICS)
def test_off_pins_the_defect_honorific_stripped(abbrev, desc, name):
    """FLAG OFF = today's bytes: the abbreviation is split off as a 3-char
    chunk, that chunk fails the length test, and the person's name goes with
    it — either the line starts mid-name, or the whole clause is gone."""
    out = _text('Curriculum Night', desc)
    assert name not in out, out
    assert out.startswith(name.split()[-1]) or name.split()[-1] not in out, out


@pytest.mark.parametrize('abbrev,desc,name', HONORIFICS)
def test_on_keeps_the_honorific_attached_to_the_name(abbrev, desc, name):
    _on()
    out = _text('Curriculum Night', desc)
    assert name in out, out


def test_on_keeps_a_single_letter_initial_attached():
    """Shape, not vocabulary: "J." is an initial, so it is not a boundary."""
    _on()
    desc = 'Pickup is at the side door. J. Kaplan will meet the bus.'
    assert 'J. Kaplan' in _text('Pickup', desc)


def test_street_abbreviation_mid_sentence():
    """"79th St. & Columbus" is the case the SIBLING splitter
    (`_split_camp_logistics`) already guarded with its `(?=[A-Z0-9])` opener
    lookahead — but the description path never had that guard, so OFF it splits
    after "St." and drops the meeting corner AND the time. ON, both the opener
    class and the abbreviation guard apply and the address survives whole."""
    desc = 'Meet at the corner of 79th St. & Columbus at 8:15 am sharp.'
    assert _text('Meet point', desc) == 'Meet at the corner of 79th St.'
    _on()
    assert _text('Meet point', desc) == desc


# ---------------------------------------------------------------------------
# Fragments — what the 25-char floor was actually reaching for
# ---------------------------------------------------------------------------

def test_a_genuine_fragment_is_never_chosen_as_the_lead():
    """"RSVP" has an actionable marker and would otherwise be hoisted to the
    front of the line. It is a FRAGMENT (it does not close), so it may not
    lead. It is not deleted either — deleting content is the defect under
    repair — it simply stays where the email put it."""
    _on()
    desc = 'The annual fall carnival is on the front lawn this Saturday. RSVP'
    out = _text('Fall carnival', desc)
    assert out.startswith('The annual fall carnival'), out
    assert 'RSVP' in out, out


def test_a_closed_short_sentence_may_lead():
    """The other side of the same test: "Bring $5." closes, so it IS a sentence
    and the actionable-lead rule applies to it."""
    _on()
    desc = 'The book fair runs all week in the library during lunch. Bring $5.'
    assert _text('Book fair', desc).startswith('Bring $5.')


def test_is_sentence_shaped_is_shape_not_length():
    for s in ('Wear cleats.', 'Cash only.', 'No siblings.', 'Bring $5.',
              'Rain or shine.', 'Go!', 'Now?', 'He said "no thanks."'):
        assert is_sentence_shaped(s), s
    for s in ('RSVP', 'No transportation provi', 'Please', '', '   '):
        assert not is_sentence_shaped(s), s


# ---------------------------------------------------------------------------
# The shared splitter
# ---------------------------------------------------------------------------

def test_split_sentences_loses_nothing():
    for desc in [d for _t, d, _s in PAIRED_SPECIMENS] + \
                [d for _a, d, _n in HONORIFICS]:
        assert ' '.join(split_sentences(desc)) == desc


def test_split_sentences_abbreviations_are_not_boundaries():
    assert split_sentences('Screenings are Thursday. Dr. Patel is here.') == [
        'Screenings are Thursday.', 'Dr. Patel is here.']
    assert split_sentences('Meet at 79th St. & Columbus.') == [
        'Meet at 79th St. & Columbus.']


def test_split_sentences_splits_on_a_currency_opener():
    """A sentence that opens with a price is still a sentence — gluing it to the
    previous one moves the amount into the wrong claim."""
    assert split_sentences('Check in 30 min before start. $1,269 total.') == [
        'Check in 30 min before start.', '$1,269 total.']


def test_split_sentences_fail_open():
    assert split_sentences(None) == []
    assert split_sentences('') == []
    assert split_sentences('no terminal punctuation here') == [
        'no terminal punctuation here']


# ---------------------------------------------------------------------------
# The sibling splitter (camp logistics bullets) — same defect, same flag
# ---------------------------------------------------------------------------

CAMP_CORPUS = [
    'Bus leaves at 8:00 am. Pickup is at 4:00 pm.',
    'Meet at the corner of 79th St. & Columbus at 8:15 am sharp.',
    'Lunch NOT provided. Bring a water bottle.\nSunscreen required.',
    'Cost: $1,250. Ages 8-18, all skill levels.',
    '',
    'One line only',
]


@pytest.mark.parametrize('text', CAMP_CORPUS)
def test_camp_splitter_off_is_byte_identical(text):
    """OFF, `_split_camp_logistics` is the shipped regex verbatim."""
    expected = []
    seen = set()
    for chunk in re.split(r'\n+', text or ''):
        chunk = chunk.strip()
        if not chunk:
            continue
        for sent in re.split(r'(?<=[.!?…])\s+(?=[A-Z0-9])', chunk):
            sent = sent.strip()
            if not sent or sent.lower() in seen:
                continue
            seen.add(sent.lower())
            expected.append(sent)
    assert _split_camp_logistics(text) == expected


def test_camp_splitter_on_stops_breaking_honorifics():
    text = 'Drop-off is at the gym. Ms. Alvarez signs campers in.'
    assert _split_camp_logistics(text) == [
        'Drop-off is at the gym.', 'Ms.', 'Alvarez signs campers in.']
    _on()
    assert _split_camp_logistics(text) == [
        'Drop-off is at the gym.', 'Ms. Alvarez signs campers in.']


# ---------------------------------------------------------------------------
# End to end — through the REAL render path, not the helper
# ---------------------------------------------------------------------------

@pytest.fixture
def sender(temp_db):
    email = f'dsf-{uuid.uuid4().hex[:8]}@example.com'
    uid = temp_db.create_user(email, uuid.uuid4().hex, 'Laura')
    temp_db.update_user(uid, timezone='America/New_York')
    temp_db.add_child(uid, 'Sawyer', grade='2', school='Riverdale Country')
    temp_db.add_child(uid, 'Eleanor', grade='4', school='Riverdale Country')

    def _mk():
        return DigestSender(None, 'https://dailynest.io', temp_db, user_id=uid)
    return _mk


def _parsed(sender_obj, specs):
    from datetime import timedelta
    now = sender_obj._v2_now_local()
    events = []
    for n, kid, title, desc in specs:
        events.append({'title': title,
                       'date': (now + timedelta(days=n)).strftime('%Y-%m-%d'),
                       'child': kid, 'location': '', 'description': desc})
    return {'summary': '', 'events': events, 'action_items': [],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


E2E_SPECS = [
    (1, 'Sawyer', 'Picture Day',
     'Order forms due at drop-off. Uniform required.'),
    (2, 'Sawyer', 'Field Trip to the Bronx Zoo',
     'Permission slip and bagged lunch required. Wear school t-shirt.'),
    (3, 'Eleanor', 'Curriculum Night',
     '7:00 PM. Ms. Alvarez will cover the year in math and reading.'),
]


def _visible(html):
    txt = re.sub(r'<[^>]+>', ' ', html)
    for a, b in (('&#x27;', "'"), ('&amp;', '&'), ('&quot;', '"'),
                 ('&nbsp;', ' ')):
        txt = txt.replace(a, b)
    return re.sub(r'\s+', ' ', txt)


def test_e2e_flag_off_the_digest_ships_without_them(sender):
    """The full digest HTML, flag OFF: three real obligations are simply not in
    the email a parent receives."""
    s = sender()
    html = s._generate_html_v2(_parsed(s, E2E_SPECS), email_count=9)
    vis = _visible(html)
    assert 'Uniform required' not in vis
    assert 'Wear school t-shirt' not in vis
    assert 'Ms. Alvarez' not in vis
    # ...and the rows themselves DID render, which is what made it silent.
    assert 'Picture Day' in vis and 'Curriculum Night' in vis


def test_e2e_flag_on_the_short_sentences_reach_the_final_html(sender):
    _on()
    s = sender()
    html = s._generate_html_v2(_parsed(s, E2E_SPECS), email_count=9)
    vis = _visible(html)
    assert 'Uniform required' in vis
    assert 'Wear school t-shirt' in vis
    assert 'Ms. Alvarez' in vis


def test_e2e_flag_on_never_removes_what_off_already_showed(sender):
    """Direction check on the whole email: ON is a superset of the description
    text OFF rendered."""
    s = sender()
    off = _visible(s._generate_html_v2(_parsed(s, E2E_SPECS), email_count=9))
    _on()
    on = _visible(sender()._generate_html_v2(_parsed(sender(), E2E_SPECS),
                                             email_count=9))
    for phrase in ('Order forms due at drop-off',
                   'Permission slip and bagged lunch required',
                   'will cover the year in math and reading'):
        assert phrase in off and phrase in on, phrase


def test_flag_is_read_at_call_time(sender):
    """No import-time capture: flipping the env var between two calls on the
    SAME sender object changes the bytes, which is what makes the rollback a
    single env-var unset with no redeploy."""
    s = sender()
    first = s._generate_html_v2(_parsed(s, E2E_SPECS), email_count=9)
    _on()
    second = s._generate_html_v2(_parsed(s, E2E_SPECS), email_count=9)
    assert 'Uniform required' not in _visible(first)
    assert 'Uniform required' in _visible(second)


@pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', '', 'maybe'])
def test_only_explicit_truthy_values_enable_it(val):
    os.environ[FLAG] = val
    assert 'Uniform required' not in _text(
        'Picture Day', 'Order forms due at drop-off. Uniform required.')


def test_malformed_description_still_fails_open():
    """A non-string description must render nothing rather than raise and take
    the row's Dismiss/Add affordances down with it."""
    for bad in (None, 123, {'a': 1}, []):
        assert _text('Picture Day', bad) == ''
        _on()
        assert _text('Picture Day', bad) == ''
        os.environ.pop(FLAG, None)
