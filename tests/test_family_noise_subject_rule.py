"""FAMILY_NOISE_SUBJECT_RULE — the family-noise residue prompt, in two states.

WHY THIS EXISTS (2026-08-02, unattributed-visibility finding). The founder's
directive, stated repeatedly: "Not being able to assign a kid to an event should
never make the event go away. It can just not have an attribution, that is
totally fine." `family_filters.apply_family_noise_guard` is the single biggest
producer of the gap between how often unattributed and kid-named events get
hidden — family_noise is ~89% of it, 671 events across 49 users in 60 days — and
it is STRUCTURALLY only ever run on items we failed to attribute (the immunity
gate at :1056 exempts every kid-named row). So every over-drop it makes lands
exclusively on the rows the directive protects.

THE PRINCIPLE: a drop must rest on POSITIVE EVIDENCE that the item is noise.
Absence of a kid signal, and failure to understand an item, are not evidence.

WHAT THESE TESTS CAN AND CANNOT PROVE. A prompt change cannot be unit-tested —
there is no offline oracle for what a model does with new wording. These tests
pin exactly two things:
  (a) flag OFF => the prompt string is BYTE-IDENTICAL to the shipped one, so the
      rollback is provably a no-op;
  (b) flag ON  => the three intended edits are present, the deterministic
      cascade is untouched, and no code path changed.
The REAL proof is /admin/family-noise-replay: replay the already-hidden
family_noise events through both prompts and hand-inspect the diff. The
specimens named in `SPECIMENS_MUST_FLIP` must flip to keep; the ones in
`SPECIMENS_MUST_STAY_DROPPED` must stay dropped.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import family_filters
from family_filters import (
    apply_family_noise_guard,
    build_residue_prompt,
    deterministic_verdict,
    family_noise_subject_rule_enabled,
    is_adult_life_noise,
    is_unenrolled_vendor_catalog,
)

# The exact shipped (flag-OFF) prompt head, frozen here as a literal. If a
# future edit changes the OFF prompt, this test fails and the author has to say
# so out loud instead of silently moving the rollback target.
FROZEN_OFF_HEAD = (
    "You are tightening a parent's school/kid digest — it has too much non-kid junk. "
    "For EACH numbered item decide KEEP or DROP.\n"
    "KEEP only items clearly about the CHILD's life: their school, classes, camps, kid "
    "sports/arts/activities, playdates, kid parties, child medical/care, and school "
    "logistics (dismissals, last day, picture day, supply lists, conferences).\n"
    "DROP: the PARENT's own adult life (adult classes like 'Psychopharm class', "
    "fitness/yoga/bootcamp/'wine down', happy hours/mixers, fundraisers/galas, work or "
    "planning meetings); cultural-institution events for a general audience "
    "(museum / gallery / concert / bookstore / library programs, festivals); adult or "
    "'open' tournament CIRCUITS (a chess 'Open'/championship series for a general/adult "
    "field — but KEEP a kids'/youth/under-age event); retail-brand store events & parties "
    "(store craft/painting/tea 'parties' that are really marketing); promotions "
    "and membership/loyalty notices; and vague, uninformative fragments that are not a "
    "concrete dated child event (e.g. 'First week', 'Cupcake pickup', 'Final session', "
    "'Term 2 starts', 'Full season', 'Program A').\n"
    "When unsure: KEEP a concrete, specific child event; DROP an adult-sounding, generic, "
    "or vague item.\n\n"
)

# Measured casualties from a 40-row sample of what this filter actually hid.
# These are the rows the replay MUST show flipping to keep.
SPECIMENS_MUST_FLIP = (
    'Wreck it, Rex! at Hampton Library',
    'Fairy Princess Play Date',
    'Ice Cream with the Ice Queen',
    "Shine's Art Mitzvah - 13th Anniversary Celebration",
    'Register for a GB Soccer Summer Camp week',
    'Simply Sports Fall 2026 Saturday sports',
    'Outside The Box: First class',
    'BetterPlayer Weekly Practices End',
)

# The counterweight from the same sample: real noise the filter is right to cut.
# These MUST stay dropped in the replay.
SPECIMENS_MUST_STAY_DROPPED = (
    'Class of 1998 Alumni Reunion Weekend',
    'Members Steak Dinner at the Golf Club',
    'Select your seats for Delta flight DL482',
    'Your Amex Hertz Gold status has been renewed',
    'IKEA Family members-only evening',
    'Adult Basket Weaving Workshop',
    'Adult Book Club: October pick',
)

SAMPLE = [{'title': 'Wreck it, Rex! at Hampton Library',
           'activity_type': 'other',
           'source_sender': 'events@hamptonlibrary.org'}]


def _prompt(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('FAMILY_NOISE_SUBJECT_RULE', raising=False)
    else:
        monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', value)
    return build_residue_prompt(SAMPLE, 'event')


# --------------------------------------------------------------- flag plumbing

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('FAMILY_NOISE_SUBJECT_RULE', raising=False)
    assert family_noise_subject_rule_enabled() is False


def test_flag_read_at_call_time(monkeypatch):
    monkeypatch.delenv('FAMILY_NOISE_SUBJECT_RULE', raising=False)
    assert family_noise_subject_rule_enabled() is False
    monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', '1')
    assert family_noise_subject_rule_enabled() is True
    monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', '0')
    assert family_noise_subject_rule_enabled() is False


def test_flag_accepts_house_truthy_values(monkeypatch):
    for v in ('1', 'true', 'TRUE', 'yes', 'on', ' On '):
        monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', v)
        assert family_noise_subject_rule_enabled() is True, v
    for v in ('0', 'false', 'no', 'off', '', 'maybe'):
        monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', v)
        assert family_noise_subject_rule_enabled() is False, v


# ------------------------------------------------- OFF = byte-identical prompt

def test_off_prompt_is_byte_identical_to_frozen(monkeypatch):
    """The rollback is provably a no-op: unset the env var, get the old bytes."""
    p = _prompt(monkeypatch, None)
    assert p.startswith(FROZEN_OFF_HEAD)


def test_off_and_explicit_zero_produce_identical_prompts(monkeypatch):
    assert _prompt(monkeypatch, None) == _prompt(monkeypatch, '0')


def test_off_prompt_ends_with_the_unchanged_reply_instruction(monkeypatch):
    p = _prompt(monkeypatch, None)
    assert p.endswith("Reply with ONLY one line per item in the form "
                      "'<index>:<keep|drop>', nothing else.")


def test_on_prompt_differs_from_off(monkeypatch):
    assert _prompt(monkeypatch, '1') != _prompt(monkeypatch, None)


def test_item_lines_are_identical_in_both_states(monkeypatch):
    """Only the HEAD changes. The per-item rendering (index/title/type/sender)
    and the reply instruction are the same bytes in both states."""
    off = _prompt(monkeypatch, None)
    on = _prompt(monkeypatch, '1')
    tail = ("0. title='Wreck it, Rex! at Hampton Library' type=other "
            "sender='events@hamptonlibrary.org'")
    assert tail in off and tail in on


def test_explicit_override_beats_env_in_both_directions(monkeypatch):
    """The replay endpoint forces a prompt state per call instead of mutating
    os.environ (this process also runs digest jobs in threads, so an env flip
    would change a real customer's prompt mid-run)."""
    monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', '0')
    forced_on = build_residue_prompt(SAMPLE, 'event', subject_rule=True)
    monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', '1')
    forced_off = build_residue_prompt(SAMPLE, 'event', subject_rule=False)
    assert forced_on == _prompt(monkeypatch, '1')
    assert forced_off == _prompt(monkeypatch, None)


# ------------------------------------------------------- EDIT 1: no absence-drop

def test_on_deletes_the_vague_fragment_drop_clause(monkeypatch):
    """Hiding an item BECAUSE WE COULD NOT UNDERSTAND IT is the directive
    violated in one clause. The clause and every one of its examples go."""
    on = _prompt(monkeypatch, '1')
    assert 'vague, uninformative fragments' not in on
    for example in ("'First week'", "'Cupcake pickup'", "'Final session'",
                    "'Term 2 starts'", "'Full season'", "'Program A'"):
        assert example not in on, example


def test_off_still_carries_the_vague_fragment_clause(monkeypatch):
    off = _prompt(monkeypatch, None)
    assert 'vague, uninformative fragments' in off


# ---------------------------------------------------------- EDIT 2: tie-break

def test_on_flips_the_tie_break_to_keep(monkeypatch):
    on = _prompt(monkeypatch, '1')
    assert 'When unsure, KEEP.' in on
    assert 'Drop only when an ADULT is plainly the subject' in on
    assert 'an item you cannot characterize is not grounds to drop it' in on
    # The old tie-break, which resolved ambiguity toward DROP, is gone.
    assert 'DROP an adult-sounding, generic, or vague item' not in on


def test_off_still_carries_the_drop_tie_break(monkeypatch):
    off = _prompt(monkeypatch, None)
    assert 'DROP an adult-sounding, generic, or vague item' in off


# ------------------------------- EDIT 3: subject discriminator, not institution

def test_on_deletes_the_four_institution_and_format_categories(monkeypatch):
    """Institution ("library programs -> DROP") has no child-subject
    discriminator. This is the defect Rail 3 fixed in the judge."""
    on = _prompt(monkeypatch, '1')
    for gone in ('cultural-institution events',
                 'museum / gallery / concert / bookstore / library programs',
                 'festivals',
                 "tournament CIRCUITS",
                 'retail-brand store events & parties'):
        assert gone not in on, gone


def test_on_adds_rail_3s_one_discriminator(monkeypatch):
    on = _prompt(monkeypatch, '1')
    assert 'THE PARENT IS THE ADDRESSEE; THE CHILD IS THE SUBJECT.' in on
    assert 'Being addressed to the parent NEVER makes an item adult.' in on
    assert ('If the thing that happens is done BY or FOR a child, it is kid '
            'content no matter which institution sends it or who it is '
            'addressed to.') in on


def test_on_keeps_the_evidence_based_drop_clauses(monkeypatch):
    """The counterweight: this filter does real work. The parent's-own-life and
    promotions/loyalty clauses rest on positive evidence and stay, so the
    alumni-reunion / golf-dinner / Delta / Amex / IKEA class still drops."""
    on = _prompt(monkeypatch, '1')
    assert "the PARENT's own adult life" in on
    assert "'Psychopharm class'" in on
    assert 'fitness/yoga/bootcamp' in on
    assert 'happy hours/mixers, fundraisers/galas' in on
    assert 'promotions and membership/loyalty notices' in on


def test_rule_count_goes_down(monkeypatch):
    """The moratorium's trade: this change DELETES rules, it does not add one.
    Semicolon-delimited drop clauses in the DROP sentence."""
    def _drop_clauses(p):
        line = [l for l in p.split('\n') if l.startswith('DROP:')][0]
        return len(line.split(';'))
    assert _drop_clauses(_prompt(monkeypatch, '1')) < \
        _drop_clauses(_prompt(monkeypatch, None))


# ------------------------------------------ the deterministic cascade is untouched

def _det(title, sender='info@example.com', at=None):
    return deterministic_verdict(
        {'title': title, 'source_sender': sender, 'activity_type': at}, 'event')


def test_deterministic_verdicts_identical_in_both_flag_states(monkeypatch):
    """Only the residue PROMPT moves. Every deterministic drop
    (marketing-domain, promo-title, package-pickup, broadcaster) and every
    hard-keep fence rests on positive evidence and is untouched."""
    cases = [
        ('Save 40% sitewide this weekend', 'deals@shop.com', None),
        ('Under Age 13 Championship', 'info@continentalchess.com', None),
        ('Winter Open Championship', 'info@continentalchess.com', None),
        ('All School Assembly', 'head@school.org', None),
        ('Your package is ready for pickup in the mailroom', 'front@bldg.com', None),
        ('Field Day', 'office@school.edu', 'school'),
        ('New Camper Orientation', 'info@camptakajo.com', None),
        ('Ice Cream with the Ice Queen', 'hello@castleandcrown.com', 'other'),
    ]
    monkeypatch.delenv('FAMILY_NOISE_SUBJECT_RULE', raising=False)
    off = [_det(*c) for c in cases]
    monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', '1')
    on = [_det(*c) for c in cases]
    assert off == on


def test_attribution_immunity_gate_unchanged_in_both_states(monkeypatch):
    """D1 stays. A kid-attributed row is never judged by this filter — removing
    that gate would run the noise filter on kid-named items and hide MORE."""
    items = [{'title': 'Adult Book Club: October pick', 'child_name': 'Jack',
              'source_sender': 'books@club.com'}]
    for v in (None, '1'):
        if v is None:
            monkeypatch.delenv('FAMILY_NOISE_SUBJECT_RULE', raising=False)
        else:
            monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', v)
        kept, filtered = apply_family_noise_guard(
            [dict(items[0])], item_kind='event', use_llm=False)
        assert len(kept) == 1 and not filtered


def test_no_llm_means_residue_is_kept_in_both_states(monkeypatch):
    """Bias-keep is unchanged: with the model unavailable the ambiguous residue
    survives, in both flag states."""
    it = {'title': 'Outside The Box: First class', 'child_name': 'Family',
          'source_sender': 'hello@outsidethebox.org'}
    for v in (None, '1'):
        if v is None:
            monkeypatch.delenv('FAMILY_NOISE_SUBJECT_RULE', raising=False)
        else:
            monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', v)
        kept, filtered = apply_family_noise_guard(
            [dict(it)], item_kind='event', use_llm=False)
        assert len(kept) == 1 and not filtered


# ------------------------------------------------- measurement: which path drop

def test_deterministic_drop_is_tagged_deterministic():
    it = {'title': 'Save 40% sitewide this weekend', 'child_name': 'Family',
          'source_sender': 'deals@shop.com'}
    kept, filtered = apply_family_noise_guard([it], item_kind='event',
                                              use_llm=False)
    assert len(filtered) == 1
    assert filtered[0]['_filter_reason'] == 'family_noise'
    assert filtered[0]['_family_noise_path'] == 'deterministic'


def test_llm_drop_is_tagged_llm():
    it = {'title': 'Members Steak Dinner at the Golf Club',
          'child_name': 'Family', 'source_sender': 'club@golf.com'}
    kept, filtered = apply_family_noise_guard(
        [it], item_kind='event', _llm=lambda items, kind: {0: False})
    assert len(filtered) == 1
    assert filtered[0]['_filter_reason'] == 'family_noise'
    assert filtered[0]['_family_noise_path'] == 'llm'


def test_hidden_reason_string_is_still_the_bare_family_noise():
    """database._reason_is_floored matches 'family_noise' EXACTLY, so the path
    can never ride in the reason as a sub-reason. It goes to a quality event."""
    from database import _reason_is_floored
    it = {'title': 'Save 40% sitewide this weekend', 'child_name': 'Family',
          'source_sender': 'deals@shop.com'}
    _, filtered = apply_family_noise_guard([it], item_kind='event',
                                           use_llm=False)
    assert filtered[0]['_filter_reason'] == 'family_noise'
    assert _reason_is_floored('family_noise') is False


def test_kept_items_carry_no_path_tag():
    it = {'title': 'All School Assembly', 'child_name': 'Family',
          'source_sender': 'head@school.org'}
    kept, filtered = apply_family_noise_guard([it], item_kind='event',
                                              use_llm=False)
    assert not filtered
    assert '_family_noise_path' not in kept[0]


# ------------------------------------------------------------- flag registered

def test_flag_is_registered_for_admin_flags():
    """R10: registry absence reads as "unknown in production"."""
    import web_server
    names = {row[0] for row in web_server._KNOWN_FLAGS}
    assert 'FAMILY_NOISE_SUBJECT_RULE' in names
    # The kill switches the guard rides on, so /admin/flags can answer "is the
    # family-noise guard even running?".
    assert 'FAMILY_NOISE_FILTER' in names
    assert 'FAMILY_NOISE_LLM' in names


# ------------------------------------------------- the A/B replay instrument

def test_replay_endpoint_fails_closed(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    assert client.get('/admin/family-noise-replay?key=wrong').status_code == 404


def test_replay_endpoint_404s_when_admin_key_unset(client, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert client.get('/admin/family-noise-replay?key=').status_code == 404


def test_replay_reports_nothing_to_replay_on_an_empty_window(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    d = client.get('/admin/family-noise-replay?key=test-admin-key-only').get_json()
    assert d['rows'] == 0


def test_replay_never_mutates_the_process_flag(client, temp_db, monkeypatch):
    """The endpoint forces the prompt state per call. If it flipped os.environ
    instead, a digest running in one of this process's scheduler threads would
    silently get the other prompt for the duration of the replay."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('FAMILY_NOISE_SUBJECT_RULE', '0')
    # Hermetic: no key => _classify_residue_llm short-circuits to keep-all, so
    # this test never makes a model call even on a machine with a real key set.
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    uid = temp_db.create_user('replay@example.com', 'g-replay-1', 'Replay')
    temp_db.add_pending_event(
        'ev-replay-1', 'Wreck it, Rex! at Hampton Library',
        '2026-08-20T10:00:00', child_name='Family', user_id=uid)
    temp_db.mark_event_hidden(uid, 'ev-replay-1', 'family_noise')
    client.get('/admin/family-noise-replay?key=test-admin-key-only&days=60')
    assert os.environ.get('FAMILY_NOISE_SUBJECT_RULE') == '0'


def test_hidden_family_noise_query_returns_only_that_reason(temp_db):
    uid = temp_db.create_user('q@example.com', 'g-q-1', 'Q')
    temp_db.add_pending_event('ev-q-1', 'Fairy Princess Play Date',
                              '2026-08-20T10:00:00', child_name='Family',
                              user_id=uid)
    temp_db.add_pending_event('ev-q-2', '5th Grade Celebration',
                              '2026-08-21T10:00:00', child_name='Family',
                              user_id=uid)
    temp_db.mark_event_hidden(uid, 'ev-q-1', 'family_noise')
    temp_db.mark_event_hidden(uid, 'ev-q-2', 'grade_mismatch')
    rows = temp_db.get_hidden_family_noise_events(days=60)
    assert [r['title'] for r in rows] == ['Fairy Princess Play Date']


def test_specimen_lists_are_documented_and_disjoint():
    """The replay's go/no-go seed. Kept in code so the acceptance criteria for
    flipping this flag can't drift out of the repo into a transcript."""
    assert set(SPECIMENS_MUST_FLIP).isdisjoint(SPECIMENS_MUST_STAY_DROPPED)
    assert len(SPECIMENS_MUST_FLIP) >= 6
    assert len(SPECIMENS_MUST_STAY_DROPPED) >= 5


def test_rooftop_on_named_kid_drops():
    """Meg: Raebo rooftop sat on Eddie and the immunity gate kept it."""
    assert is_adult_life_noise("Raebo's Rooftop Bar & Grille Summerfest 2.0")
    items = [{'title': "Raebo's Rooftop Bar & Grille Summerfest 2.0",
              'child_name': 'Eddie', 'source_sender': 'invite@raebo.com'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False)
    assert not kept and len(filtered) == 1


def test_webinar_on_named_kid_drops():
    items = [{'title': 'Register for any Morgan Stanley Webinar Wednesday sessions',
              'child_name': 'Millie'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='action', use_llm=False)
    assert not kept and len(filtered) == 1


def test_fifth_birthday_is_not_adult_life():
    assert not is_adult_life_noise("Jack's 5th birthday party Saturday")
    items = [{'title': "Jack's 5th birthday party Saturday",
              'child_name': 'Jack'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False)
    assert kept and not filtered


def test_nory_drops_when_household_does_not_attend():
    kids = [{'name': 'Louie', 'camp': 'Ramapo'},
            {'name': 'Charlie', 'camp': 'Takajo'}]
    assert is_unenrolled_vendor_catalog(
        'NORY Explorers Week 3 (Boston & NYC)', kids)
    items = [{'title': 'NORY Explorers Week 3 (Boston & NYC)',
              'child_name': 'Family'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False, children=kids)
    assert not kept and len(filtered) == 1


def test_nory_stays_when_household_lists_it():
    kids = [{'name': 'Louie', 'camp': 'NORY; Camp Ramapo'}]
    assert not is_unenrolled_vendor_catalog(
        'NORY Explorers Week 3 (Boston & NYC)', kids)
    items = [{'title': 'NORY Explorers Week 3 (Boston & NYC)',
              'child_name': 'Family'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False, children=kids)
    # Camp-title fence still keeps an enrolled NORY week.
    assert kept and not filtered


def test_nory_without_roster_fail_opens():
    """No children passed → do not invent an unenrolled hide."""
    assert not is_unenrolled_vendor_catalog('NORY Explorers Week 3', None)
    items = [{'title': 'NORY Explorers Week 3', 'child_name': 'Family'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False)
    assert kept and not filtered


def test_temple_adult_catalog_drops_on_named_kid():
    items = [{'title': 'Yoga for EveryBODY at Temple Sholom',
              'child_name': 'Millie'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False)
    assert not kept and len(filtered) == 1


def test_challah_bake_is_not_adult_life():
    """Kid-adjacent synagogue, not the adult catalog."""
    assert not is_adult_life_noise('Challah Bake at Temple Sholom')
    items = [{'title': 'Challah Bake at Temple Sholom', 'child_name': 'Millie'}]
    kept, filtered = apply_family_noise_guard(
        items, item_kind='event', use_llm=False)
    assert kept and not filtered
