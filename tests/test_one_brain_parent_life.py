"""The parent's own errand leaves the kid letter (founder 2026-09-06).

Read off delivered Resend HTML, Sept 4-5: the Rosenbergs' one-brain
letter carried a Paris hotel, Eiffel tickets, a passport check, a Big
Sky concierge, a Tokyo restaurant headcount and a Thanksgiving resort
guest count for three mornings running (the Remember block carries every
open saved to-do, and no floor ran on the one-brain path); Saturday's
subjects led with a salon haircut and a bakery order pickup. Now a
deterministic floor in the finalizer hides those rows recoverably, and
never touches a row that names a registered kid, reads school-shaped,
or carries kid vocabulary.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od
from digest_sender import DigestSender

CHILDREN = [
    {'name': 'Reid', 'school': 'Horace Mann', 'grade': '2nd'},
    {'name': 'Lucie', 'school': 'PS 87', 'grade': 'Pre-K'},
]
TODAY = '2026-09-06'


def _rosenberg_letter():
    return {
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [
            {'title': 'Horace Mann: first day of school', 'date': '2026-09-08',
             'child': 'Reid'},
            {'title': 'Lovella Salon: haircut with Megumi', 'date': '2026-09-06',
             'child': '', 'description': 'Your appointment is confirmed.'},
            {'title': 'The Tuxedo Club: Labor Day BBQ & Fireworks',
             'date': '2026-09-07', 'child': ''},
            {'title': 'Boston Labor Day trip', 'date': '2026-09-07',
             'child': 'Family'},
            {'title': 'Hotel Hershey field trip', 'date': '2026-09-20',
             'child': 'Reid'},
        ],
        'action_items': [
            {'task': 'Book the Paris hotel for June 19-24', 'deadline': None,
             'child': '', '_from_store': True},
            {'task': 'Secure Eiffel Tower tickets', 'deadline': None,
             'child': '', '_conserved': True},
            {'task': 'Check passport validity for the Paris trip',
             'deadline': None, 'child': ''},
            {'task': "Update Reid's passport on Global Entry",
             'deadline': None, 'child': ''},
            {'task': 'Contact Montage Big Sky concierge about the '
                     'Thanksgiving stay', 'deadline': '2026-09-10',
             'child': ''},
            {'task': 'Provide final headcount guarantee to Tokyo Record Bar',
             'deadline': '2026-09-09', 'child': ''},
            {'task': 'Follow up with NIZUC on guest count for Thanksgiving',
             'deadline': None, 'child': ''},
            {'task': 'Pick up Dot Cakes order #33973', 'deadline': '2026-09-06',
             'child': ''},
            {'task': 'Pick up the birthday cake order #4411 for the party',
             'deadline': '2026-09-06', 'child': ''},
            {'task': 'Sign up for the restaurant night fundraiser',
             'deadline': '2026-09-12', 'child': ''},
            {'task': "Book Lucie's haircut before picture day",
             'deadline': None, 'child': 'Lucie'},
            {'task': 'Complete the Introducing Your Child form',
             'deadline': '2026-09-08', 'child': 'Reid'},
        ],
    }


def _hidden_titles(parsed):
    out = set()
    for key, tk in (('events', 'title'), ('action_items', 'task')):
        for row in parsed.get(key) or []:
            if row.get('_check_hidden'):
                out.add(row[tk])
    return out


def test_parent_errands_are_found_and_kid_rows_are_not(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = _rosenberg_letter()
    findings = od.one_brain_parent_life_findings(parsed, CHILDREN)
    titles = {f['title'] for f in findings}
    assert titles == {
        'Lovella Salon: haircut with Megumi',
        'Book the Paris hotel for June 19-24',       # store-carried, still junk
        'Secure Eiffel Tower tickets',               # conserved, still junk
        'Check passport validity for the Paris trip',
        'Contact Montage Big Sky concierge about the Thanksgiving stay',
        'Provide final headcount guarantee to Tokyo Record Bar',
        'Follow up with NIZUC on guest count for Thanksgiving',
        'Pick up Dot Cakes order #33973',
    }
    assert all(f['action'] == 'hide' and f['cls'] == 'parent_life'
               for f in findings)


def test_finalizer_hides_them_and_records_the_footer(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _rosenberg_letter(), CHILDREN, today_iso=TODAY)
    hidden = _hidden_titles(parsed)
    assert 'Book the Paris hotel for June 19-24' in hidden
    assert 'Pick up Dot Cakes order #33973' in hidden
    # Names a kid, school-shaped, kid vocabulary, or no needle: untouched.
    assert "Update Reid's passport on Global Entry" not in hidden
    assert 'Hotel Hershey field trip' not in hidden
    assert 'Pick up the birthday cake order #4411 for the party' not in hidden
    assert 'Sign up for the restaurant night fundraiser' not in hidden
    assert "Book Lucie's haircut before picture day" not in hidden
    assert 'The Tuxedo Club: Labor Day BBQ & Fireworks' not in hidden
    assert 'Boston Labor Day trip' not in hidden
    assert 'Horace Mann: first day of school' not in hidden
    # Rows stay in their lists (persist stores them hidden); the footer
    # entries carry kind + title and wait for an id.
    assert len(parsed['action_items']) == 12
    footer = parsed['_one_brain_hidden']
    assert {e['kind'] for e in footer} == {'event', 'action'}
    assert all(e['id'] == '' for e in footer)


def test_kill_switch_restores_the_letter(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_PARENT_LIFE_FLOOR', '0')
    parsed = od.finalize_one_brain_letter(
        _rosenberg_letter(), CHILDREN, today_iso=TODAY)
    assert _hidden_titles(parsed) == set()
    assert '_one_brain_hidden' not in parsed


def test_floor_never_empties_the_letter(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = {
        'summary': '', 'events': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
        'action_items': [
            {'task': 'Book the Paris hotel', 'deadline': None, 'child': ''},
            {'task': 'Confirm the dinner reservation at Carbone',
             'deadline': None, 'child': ''},
        ],
    }
    parsed = od.finalize_one_brain_letter(parsed, CHILDREN, today_iso=TODAY)
    assert _hidden_titles(parsed) == set()


class _Db:
    def __init__(self):
        self.hidden = []
        self.n = 0

    def add_action_item(self, item_id, **kw):
        return item_id

    def add_pending_event(self, event_id, **kw):
        return event_id

    def mark_action_hidden(self, user_id, item_id, reason):
        self.hidden.append(('action', item_id, reason))
        return True

    def mark_event_hidden(self, user_id, event_id, reason):
        self.hidden.append(('event', event_id, reason))
        return True


def test_persist_stores_hidden_rows_hidden_and_fills_undo_ids(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _rosenberg_letter(), CHILDREN, today_iso=TODAY)
    db = _Db()
    parsed = od.persist_one_brain_letter(db, 'u1', parsed, 'https://dailynest.io')
    reasons = {r for _, _, r in db.hidden}
    assert reasons == {'parent_life'}
    assert len(db.hidden) == len(parsed['_one_brain_hidden']) == 8
    assert all(e['id'] for e in parsed['_one_brain_hidden'])
    ids = {i for _, i, _ in db.hidden}
    assert {e['id'] for e in parsed['_one_brain_hidden']} == ids
    # Visible kid rows were stored normally and kept their affordances.
    kept = [a for a in parsed['action_items'] if not a.get('_check_hidden')]
    assert all(a.get('_action_id') for a in kept)


def _sender():
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id='u1')
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = 'blair@example.com'
    sender._v2_local_now_cache = datetime(2026, 9, 6, 7, 0)
    return sender


def test_renderer_drops_hidden_rows_and_offers_one_tap_undo(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _rosenberg_letter(), CHILDREN, today_iso=TODAY)
    parsed = od.persist_one_brain_letter(
        _Db(), 'u1', parsed, 'https://dailynest.io')
    parsed['_one_brain_two_layer'] = True
    html = _sender()._generate_html_v2_one_brain(parsed, 12)
    assert 'Horace Mann: first day of school' in html
    assert 'Introducing Your Child form' in html
    # The errand is not a row anywhere above the footer.
    footer_at = html.index('Hidden by a safety check (8)')
    body = html[:footer_at]
    assert 'Paris hotel' not in body
    assert 'Tokyo Record Bar' not in body
    assert 'Lovella Salon' not in body
    # It is in the footer, with a real undo link.
    footer = html[footer_at:]
    assert 'Book the Paris hotel for June 19-24' in footer
    assert '/digest/unhide/action/' in footer
    assert '/digest/unhide/event/' in footer
    assert footer.count('>Undo</a>') == 8


# --- Sunday 2026-09-06, first morning live, graded off delivered HTML ---

def test_a_kid_pill_alone_never_saves_a_row(monkeypatch):
    """The Rosenbergs' Paris rows shipped pilled 'Reid' with no kid in
    their words twice: 2026-09-06 out of the store, and 2026-09-08
    re-emitted by the writer from the Remember block with no store
    marker at all. The pill is whoever last guessed; the words are the
    evidence."""
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = {
        'summary': '', 'events': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
        'action_items': [
            {'task': 'Book the Paris hotel for June 19-24', 'deadline': None,
             'child': 'Reid', '_from_store': True},
            {'task': 'Secure Eiffel Tower tickets for the Paris trip',
             'deadline': None, 'child': 'Reid', '_conserved': True},
            # Re-emitted by the writer from the Remember block: no
            # store marker, pilled Reid, no kid in the words.
            {'task': 'Check passport validity for the Paris trip',
             'deadline': None, 'child': 'Reid'},
            {'task': 'Crate & Barrel delivery', 'deadline': '2026-09-09',
             'child': 'Reid'},
            # Party food is kid content whatever the pill says.
            {'task': 'Pick up the cake order', 'deadline': '2026-09-06',
             'child': 'Lucie'},
            # The kid's own name in the words keeps the row.
            {'task': "Update Reid's passport on Global Entry",
             'deadline': None, 'child': 'Reid'},
            {'task': 'Complete the Introducing Your Child form',
             'deadline': '2026-09-08', 'child': 'Reid'},
        ],
    }
    parsed = od.finalize_one_brain_letter(parsed, CHILDREN, today_iso=TODAY)
    hidden = _hidden_titles(parsed)
    assert hidden == {
        'Book the Paris hotel for June 19-24',
        'Secure Eiffel Tower tickets for the Paris trip',
        'Check passport validity for the Paris trip',
        'Crate & Barrel delivery',
    }


def test_league_proof_of_age_is_kid_paperwork_not_a_passport(monkeypatch):
    """Emily Schiller: 'Submit proof of age' for a youth league was
    hidden because its description said a passport is accepted."""
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = {
        'summary': '', 'events': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
        'action_items': [
            {'task': 'Submit proof of age', 'deadline': '2026-09-10',
             'child': '', 'description': 'Upload a birth certificate or '
             'passport to the White Hawks player pack.'},
            {'task': 'Check passport validity for the Paris trip',
             'deadline': None, 'child': ''},
        ],
    }
    findings = od.one_brain_parent_life_findings(parsed, CHILDREN)
    assert {f['title'] for f in findings} == {
        'Check passport validity for the Paris trip'}


HIMMEL_CHILDREN = [
    {'name': 'Ari', 'school': 'Rodeph Sholom'},
    {'name': 'Isabel', 'school': 'Rodeph Sholom'},
    {'name': 'Layla', 'school': 'Rodeph Sholom'},
]


def _himmel_letter():
    """Jen Himmel's Saturday letter (Resend HTML id
    01a0b953-e622-70ad-9b71-5aa7b0f088a2, "DailyNest: Layla's 5th
    Birthday at SayNinja - Sep 19", delivered 7:01am ET). A nanny-search
    thread ran alongside the kids' real week: the parent's hiring,
    salary and agency rows shipped next to a real scheduled sitter and
    a real nanny pickup."""
    return {
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [
            {'title': "Layla's 5th Birthday at SayNinja",
             'date': '2026-09-19', 'child': 'Layla'},
            {'title': 'Rodeph Sholom closed', 'date': '2026-09-19',
             'child': ''},
            {'title': 'Zoom with Sara', 'date': '2026-09-19', 'child': '',
             'description': 'Catherine confirmed a nanny interview with '
                             'Sara and sent sample questions.'},
            {'title': 'Gabriella babysitter', 'date': '2026-09-19',
             'child': '', 'description': 'Saturday 6:00-11:00 pm.'},
            {'title': 'Lyndsey (babysitter)', 'date': '2026-09-20',
             'child': '', 'description': 'Sunday 5:00-9:00 pm.'},
        ],
        'action_items': [
            {'task': 'Send Catherine the nanny salary range',
             'deadline': '2026-09-20', 'child': ''},
            {'task': 'Review nanny candidates Sara and Amaya',
             'deadline': '2026-09-21', 'child': '',
             'description': 'Nannies by Noa sent Sara and Amaya.'},
            {'task': 'Review revised Nannies by Noa job spec',
             'deadline': '2026-09-22', 'child': ''},
            {'task': 'Complete the Yaya Agency intake form',
             'deadline': '2026-09-22', 'child': ''},
            {'task': 'Connect with nanny candidate on background and rates',
             'deadline': '2026-09-23', 'child': ''},
            {'task': 'Keep the nanny search moving for an ASAP start',
             'deadline': None, 'child': ''},
            {'task': 'Nanny does pickup Tuesday at 3',
             'deadline': '2026-09-22', 'child': ''},
            {'task': 'Pay the sitter for Friday',
             'deadline': '2026-09-25', 'child': ''},
            {'task': 'Leave a note for the babysitter about the peanut '
                     'allergy', 'deadline': '2026-09-19', 'child': ''},
            {'task': "Interview a nanny candidate for Isabel's afternoons",
             'deadline': '2026-09-24', 'child': ''},
        ],
    }


def test_himmel_nanny_hiring_hides_and_real_childcare_stays(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = _himmel_letter()
    findings = od.one_brain_parent_life_findings(parsed, HIMMEL_CHILDREN)
    titles = {f['title'] for f in findings}
    assert titles == {
        'Zoom with Sara',
        'Send Catherine the nanny salary range',
        'Review nanny candidates Sara and Amaya',
        'Review revised Nannies by Noa job spec',
        'Complete the Yaya Agency intake form',
        'Connect with nanny candidate on background and rates',
        'Keep the nanny search moving for an ASAP start',
    }
    # cls is 'parent_life' -- it is on _ONE_BRAIN_FLOOR_CLASSES, so
    # persist actually stores these rows hidden.
    assert all(f['action'] == 'hide' and f['cls'] == 'parent_life'
               for f in findings)


def test_himmel_finalizer_hides_hiring_and_keeps_everything_else(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _himmel_letter(), HIMMEL_CHILDREN, today_iso='2026-09-19')
    hidden = _hidden_titles(parsed)
    assert hidden == {
        'Zoom with Sara',
        'Send Catherine the nanny salary range',
        'Review nanny candidates Sara and Amaya',
        'Review revised Nannies by Noa job spec',
        'Complete the Yaya Agency intake form',
        'Connect with nanny candidate on background and rates',
        'Keep the nanny search moving for an ASAP start',
    }
    # Scheduled sitters and real childcare stay.
    assert 'Gabriella babysitter' not in hidden
    assert 'Lyndsey (babysitter)' not in hidden
    assert 'Nanny does pickup Tuesday at 3' not in hidden
    assert 'Pay the sitter for Friday' not in hidden
    assert 'Leave a note for the babysitter about the peanut allergy' \
        not in hidden
    # Names a registered kid in the row's own words: stays even though
    # it is a hiring row.
    assert "Interview a nanny candidate for Isabel's afternoons" \
        not in hidden
    # School row stays.
    assert 'Rodeph Sholom closed' not in hidden
    assert "Layla's 5th Birthday at SayNinja" not in hidden


def test_himmel_kill_switch_restores_the_letter(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_PARENT_LIFE_FLOOR', '0')
    parsed = od.finalize_one_brain_letter(
        _himmel_letter(), HIMMEL_CHILDREN, today_iso='2026-09-19')
    assert _hidden_titles(parsed) == set()
    assert '_one_brain_hidden' not in parsed


def test_flights_and_crib_rentals_are_needles(monkeypatch):
    """Himmel: a cancelled Tradewind flight led the subject. Julie
    Gessin: a BabyQuip crib rental sat in the to-dos."""
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = {
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [
            {'title': 'Tradewind Aviation: TJ2015 cancelled',
             'date': '2026-09-06', 'child': ''},
            {'title': 'Horace Mann: first day of school', 'date': '2026-09-08',
             'child': 'Reid'},
        ],
        'action_items': [
            {'task': 'Rebook cancelled Tradewind flight TJ2015',
             'deadline': '2026-09-06', 'child': ''},
            {'task': 'Follow up with BabyQuip provider Yanjiao W. to '
                     'confirm which crib to rent', 'deadline': None,
             'child': ''},
            # A kid's flight for a school trip carries kid vocabulary.
            {'task': 'Rebook the flight for the 8th grade class trip',
             'deadline': None, 'child': ''},
        ],
    }
    findings = od.one_brain_parent_life_findings(parsed, CHILDREN)
    assert {f['title'] for f in findings} == {
        'Tradewind Aviation: TJ2015 cancelled',
        'Rebook cancelled Tradewind flight TJ2015',
        'Follow up with BabyQuip provider Yanjiao W. to confirm which crib to rent',
    }
