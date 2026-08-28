"""Another app's round-up of her mail may not date a row.

Alix 2026-08-26: "this is wrong. it is made up. the last day of camp
was last week and I don't know where you would have gotten this sept 4
date."

ROUNDUP_BODY below is the real shape, converted out of the HTML of
Gmail message `1a0394d6f9da83b0` — the message that row's own "See
email" link resolves to. Pulled from her mailbox it reads:

    From:    alixgrosbard+cc@gmail.com
    To:      alixgrosbard@gmail.com
    Subject: 💌 Your Day Ahead 08/25/2026
    Labels:  SENT, INBOX
    Footer:  "CC is an experimental AI productivity agent and can make
              mistakes, so double-check it ... labs-cc-support@google.com"

So `+cc` is Google Labs "CC", a third-party AI assistant on her Gmail,
not a DailyNest channel. The three lines the writer fused are here
verbatim and sit far apart in the body: the ending language came from
the basketball and gymnastics lines, and the only September 4 in the
whole email is an ECFS photo-ID deadline.

The inverse is pinned too: a parent forwarding one genuine school
email is the channel she chose, and it still produces its dated event.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import pytest

import roundup_source as rs
import oneshot_digest
from test_roundup_corroboration import FakeGmail


SELF = 'alixgrosbard@gmail.com'

# The real body SHAPE, not a paraphrase of it. What the pipeline holds
# is markdown: gmail_client._extract_body takes the richer part and runs
# the HTML through html2text, so every item arrives as
# "    * **ECFS:** Submit ... [🔗 View form](https://gmail.app.goo.gl/...)".
# The plain-text part of this same message is the literal string "...",
# so a test written against clean prose would prove nothing about
# production. Wording, bullet nesting, emphasis, section headings and
# the gmail.app.goo.gl backlinks are copied out of the real conversion;
# the item list is trimmed from ~35 to the ones that matter here plus
# enough of the fan-out to be honest about the body's density.
_BACKLINK = ('https://gmail.app.goo.gl/?link=https%3A//mail.google.com/mail/'
             '%3Faccount%3Dalixgrosbard%40gmail.com%26tf%3Dcv%23th%3D'
             '%23thread-f%3A1874402565335736441')

ROUNDUP_BODY = (
    "\U0001f44b Happy Tuesday, Alix! Here's your daily brief.\n\n"
    "\u2709\ufe0f Reply for updates or corrections\n\n"
    "Top of mind\n\n"
    "  * 5 min Confirm catch-up with Dr. Tovah Klein, who offered a 10:15 AM "
    "slot today to discuss child dynamics during the end-of-summer "
    f"transition [\U0001f517 View email]({_BACKLINK})\n"
    "    * **Playdate:** Reply to Michael Pastor at "
    "[\u2709\ufe0f mikejpastor@gmail.com](mailto:mikejpastor@gmail.com) to "
    "coordinate a playdate for Jack\n"
    "    * **Fiverr:** Finalize the project with Yael Rozanes to meet the "
    f"completion request [\U0001f517 View message]({_BACKLINK})\n"
    "    * **Medical:** Schedule back-to-school physicals for Jack and Lucie "
    "with Elliston Pediatrics and submit required school forms "
    f"[\U0001f517 View details]({_BACKLINK})\n"
    "  * 1 hr Resolve critical DailyNest operational and development issues "
    f"[\U0001f517 View system alert]({_BACKLINK})\n"
    "    * **System Health:** Investigate 33 failing self-checks and 1,226 "
    "likely-missed emails, including coverage gaps for various summer "
    "camps.\n"
    "    * **Blog Post:** Force the publication of 'Best Back-to-School Apps "
    "2026' or wait until Thu, Aug 27 to bypass stagger logic "
    f"[\U0001f517 View failure]({_BACKLINK})\n"
    "  * Today \u2022 9:00 AM \u2022 **Future Stars Basketball Camp** (6h) "
    "for Jack at Future Stars Southampton "
    f"[\U0001f4c5 View event]({_BACKLINK})\n"
    "    * **Amazon:** Order #114-1946271-3010634 (Team Pin and Patch) for "
    "Stephanie is scheduled to arrive today.\n"
    "    * **Manus AI:** Data restoration for your subscription and task "
    "data was scheduled to begin today "
    f"[\U0001f517 View status]({_BACKLINK})\n"
    "\nFYI\n\n"
    "  * Wed, Aug 26 \u2022 Activities and deliveries for the day "
    f"[\U0001f4c5 See camp event]({_BACKLINK})\n"
    "    * **Mary:** First practice for OWSC Development Academy "
    f"[\U0001f517 View info]({_BACKLINK})\n"
    "    * **Zara:** Shipment 1 (23 items) scheduled for delivery to Apt 9F "
    f"[\U0001f517 View tracking]({_BACKLINK})\n"
    "    * **Jack:** Basketball League season ends today "
    f"[\U0001f517 View reminder]({_BACKLINK})\n"
    "    * **Lucie & Jack:** Summer session ends for NYC Elite Gymnastics "
    f"[\U0001f517 View info]({_BACKLINK})\n"
    "    * **John:** Breck Night at Target Field "
    f"[\U0001f517 View info]({_BACKLINK})\n"
    "  * Upcoming school and household logistics.\n"
    "    * **ECFS:** Submit mandatory Parent ID photos by Fri, Sep 4 for "
    f"building access [\U0001f517 View form]({_BACKLINK})\n"
    "    * **Lawson-Fenning:** Pickup for the side table is coordinated for "
    f"the week of Mon, Sep 7 [\U0001f517 View invoice]({_BACKLINK})\n"
    "    * **Gymnastics:** Lucie is confirmed on the waitlist for Shining "
    "Starz at NYC Elite UWS for the Tue, Sep 1 slot "
    f"[\U0001f517 View status]({_BACKLINK})\n"
    "\nCC Calendar Updates\n\n"
    "  * **New:** Lucie & Jennie Playdate \u2014 September 14, 2026 3:30pm "
    f"ET \u00b7 [\U0001f517 Source email]({_BACKLINK})\n"
    "\nMake it count!\n\nCC - Google Labs\n\n"
    "alixgrosbard+cc@gmail.com\n\n* * *\n\n"
    "CC is an experimental AI productivity agent and can make mistakes, so "
    "double-check it. For support/feedback, contact "
    "[labs-cc-support@google.com](mailto:labs-cc-support@google.com) or "
    "disconnect [here](https://myaccount.google.com/connections).\n"
    "Known issue: \U0001f517 source links do not always work on mobile.\n"
)

ROUNDUP_EMAIL = {
    'gmail_id': '1a0394d6f9da83b0',
    'sender': 'alixgrosbard+cc@gmail.com',
    'subject': '\U0001f48c Your Day Ahead 08/25/2026',
    'date': '2026-08-25',
    'body': ROUNDUP_BODY,
}

# The second one the same morning, per prod logs.
ROUNDUP_EMAIL_2 = dict(
    ROUNDUP_EMAIL, gmail_id='1a03dbb887aa3191',
    subject='\U0001f48c Your Day Ahead 08/26/2026')


# The 2026-08-27 Theme Day class. I could not find a "Your Day Ahead
# 08/27/2026" message in Gmail (newest CC brief in the mailbox is
# 08/25). The letter she got that morning (Gmail id 1a042e8df188bc68,
# subject "Lucie has Theme Day today", 7:09am ET) led with
# "Ramapo Country Day Camp: Theme Day" for Lucie. This fixture is the
# real CC html2text shape already pinned above, plus the named Theme
# Day line that class produces — a confident labelled claim, which is
# exactly what ROUNDUP_NOT_A_SOURCE lets through.
THEME_DAY_BODY = ROUNDUP_BODY.replace(
    "  * Today \u2022 9:00 AM \u2022 **Future Stars Basketball Camp**",
    "    * **Theme Day:** Lucie has Theme Day today at camp "
    f"[\U0001f517 View email]({_BACKLINK})\n"
    "  * Today \u2022 9:00 AM \u2022 **Future Stars Basketball Camp**",
    1)

THEME_DAY_EMAIL = dict(
    ROUNDUP_EMAIL,
    gmail_id='theme-day-cc-0827',
    subject='\U0001f48c Your Day Ahead 08/27/2026',
    date='2026-08-27',
    body=THEME_DAY_BODY,
)


def _shipped_row():
    """The row as it rendered in her 8:16am letter."""
    return {
        'title': 'Ramapo Country Day Camp: last day',
        'date': '2026-09-04',
        'child': 'Jack',
        'description': 'Last day of Summer Camp 2026.',
        'source_subject': 'Your Day Ahead 08/25/2026',
        'gmail_id': '1a0394d6f9da83b0',
    }


def _findings(parsed, emails=(ROUNDUP_EMAIL,), self_email=SELF,
              mailbox=None, gmail=None):
    """`mailbox` is the WHOLE mailbox the corroboration search can reach,
    Trash and Spam included — a different thing from `emails`, which is
    only the slice the letter was written from. The default is an empty
    mailbox: a search that ran, completed, and found nothing, which is
    the one and only state in which a date may be removed."""
    return rs.findings(parsed, list(emails),
                       oneshot_digest._is_store_floor, self_email,
                       gmail=gmail or FakeGmail(mailbox or {}))


@pytest.fixture
def guard_on(monkeypatch):
    monkeypatch.setenv('ROUNDUP_NOT_A_SOURCE', '1')
    monkeypatch.delenv('ROUNDUP_NEVER_EVIDENCE', raising=False)


@pytest.fixture
def guard_off(monkeypatch):
    monkeypatch.delenv('ROUNDUP_NOT_A_SOURCE', raising=False)
    monkeypatch.delenv('ROUNDUP_NEVER_EVIDENCE', raising=False)


@pytest.fixture
def never_on(monkeypatch):
    """The 2026-08-27 Theme Day class: named claims lose date and kid."""
    monkeypatch.setenv('ROUNDUP_NOT_A_SOURCE', '1')
    monkeypatch.setenv('ROUNDUP_NEVER_EVIDENCE', '1')


# ------------------------------------------------------ what the email is

def test_the_body_really_is_the_shape_we_think():
    """The premise, pinned so it cannot rot: the ending language and the
    Sep 4 are both in there, far apart, and Ramapo never is."""
    assert 'Basketball League season ends today' in ROUNDUP_BODY
    assert 'Summer session ends for NYC Elite Gymnastics' in ROUNDUP_BODY
    assert 'Submit mandatory Parent ID photos by Fri, Sep 4' in ROUNDUP_BODY
    assert 'ramapo' not in ROUNDUP_BODY.lower()
    assert 'last day' not in ROUNDUP_BODY.lower()
    # Sep 4 appears exactly once, on the photo-ID deadline.
    assert ROUNDUP_BODY.count('Sep 4') == 1


def test_it_is_recognised_as_a_roundup():
    assert rs.is_roundup(ROUNDUP_EMAIL, SELF) is True


def test_every_signal_family_fires_on_it():
    s = rs.roundup_signals(ROUNDUP_EMAIL, SELF)
    assert s['brief_subject'], 'recurring title plus a rolling date'
    assert s['assistant_marker'], 'the "can make mistakes" disclaimer'
    assert s['self_alias'], '+cc is a plus-alias of her own address'
    assert s['fanout'], 'many independent labelled items'
    assert s['backlinks'], 'links back into her own mailbox'


def test_the_cc_alias_is_her_own_mailbox():
    """Why the sender is not a stranger, and why that alone may not
    condemn it."""
    assert rs._norm_addr('alixgrosbard+cc@gmail.com') == SELF


# ------------------------------------------------------------- the payoff

def test_sep_4_cannot_travel_onto_the_camp_row(guard_on):
    out = _findings({'events': [_shipped_row()], 'action_items': []})
    assert len(out) == 1
    assert out[0]['action'] == 'undate'
    assert out[0]['cls'] == 'roundup_source_not_evidence'
    assert out[0]['kind'] == 'event' and out[0]['idx'] == 0


def test_the_row_survives_and_the_friday_does_not(guard_on):
    parsed = {'events': [_shipped_row()], 'action_items': []}
    oneshot_digest.apply_check_actions(parsed, _findings(parsed))
    assert len(parsed['events']) == 1, 'the row must never be removed'
    row = parsed['events'][0]
    assert row['title'] == 'Ramapo Country Day Camp: last day'
    assert not row.get('date'), 'the invented Friday must be gone'
    assert row.get('_check_undated')


def test_the_real_ecfs_deadline_is_not_collateral_damage(guard_on):
    """The photo-ID form the Sep 4 was stolen FROM is a real ECFS ask.
    Cited to the school's own email, it keeps its date."""
    original = {
        'gmail_id': 'ecfs-01',
        'sender': 'communications@ecfs.org',
        'subject': 'Parent ID photos due',
        'body': 'Please submit mandatory Parent ID photos by Friday, '
                'September 4 for building access.',
    }
    row = {'task': 'Submit ECFS Parent ID photos',
           'deadline': '2026-09-04', 'gmail_id': 'ecfs-01'}
    out = _findings({'events': [], 'action_items': [row]},
                    emails=(ROUNDUP_EMAIL, original))
    assert out == []


def test_an_action_row_undates_too(guard_on):
    parsed = {'events': [], 'action_items': [{
        'task': 'Ramapo Country Day Camp: last day',
        'deadline': '2026-09-04',
        'gmail_id': '1a0394d6f9da83b0',
    }]}
    out = _findings(parsed)
    assert len(out) == 1 and out[0]['kind'] == 'action'
    oneshot_digest.apply_check_actions(parsed, out)
    assert len(parsed['action_items']) == 1
    assert not parsed['action_items'][0].get('deadline')


def test_the_cheap_pre_gate_cannot_change_a_verdict():
    """`is_roundup` skips the expensive shape scan when no cheap machine
    signal fires, because the verdict needs one either way. Pinned
    against the slow path on a spread of shapes so the shortcut can never
    quietly start disagreeing with the rule it is standing in for."""
    school_newsletter = {
        'gmail_id': 'n-1', 'sender': 'news@ecfs.org',
        'subject': 'Fieldston Weekly',
        'body': '**Monday:** assembly\n**Tuesday:** trip\n'
                '**Wednesday:** picture day\n**Thursday:** early close\n'
                '**Friday:** field day\n**Saturday:** open house\n',
    }
    for em in (ROUNDUP_EMAIL, ROUNDUP_EMAIL_2, school_newsletter,
               {'gmail_id': 'e', 'sender': 'a@b.com', 'subject': 'hi'},
               {'gmail_id': 'f', 'sender': SELF, 'subject': 'notes'}):
        s = rs.roundup_signals(em, SELF)
        slow = rs._roundup_verdict(s)
        if rs.is_submitted_by_parent(em) or rs._is_primary_platform(
                str(em.get('sender') or '')):
            continue
        assert rs.is_roundup(em, SELF) is slow, em.get('gmail_id')


def test_both_mornings_roundups_are_caught():
    ids = rs.roundup_source_ids([ROUNDUP_EMAIL, ROUNDUP_EMAIL_2], SELF)
    assert set(ids) == {'1a0394d6f9da83b0', '1a03dbb887aa3191'}


# ----------------------------------------- corroboration keeps real dates

def test_a_real_date_an_original_states_is_kept(guard_on, capsys):
    """A camp email in the window that spells the day out overrides the
    verdict, so a real item cited to the wrong messenger keeps its day."""
    original = {
        'gmail_id': 'ramapo-01',
        'sender': 'info@ramapocountydaycamp.com',
        'subject': 'Final week',
        'body': 'Our last day of camp is Friday, September 4. Buses run '
                'as usual.',
    }
    out = _findings({'events': [_shipped_row()]},
                    emails=(ROUNDUP_EMAIL, original))
    assert out == []
    assert 'date kept' in capsys.readouterr().out


def test_a_date_buried_in_trash_keeps_the_row_dated(guard_on, capsys):
    """The founder's sentence, end to end through the guard. The camp
    email is in TRASH and nowhere else, and it still saves the date."""
    out = _findings({'events': [_shipped_row()]}, mailbox={'t-1': {
        'sender': 'info@ramapocountydaycamp.com',
        'subject': 'Final week',
        'body': 'Last day of camp is Friday, September 4.',
        'labels': ['TRASH'],
    }})
    assert out == [], 'a date in the trash is still a date'
    assert 'date kept' in capsys.readouterr().out


def test_corroboration_needs_the_date_spelled_out(guard_on):
    """Mail that names the same thing but never states the day does not
    rescue the day. A weekday or proximity guess is what produced the
    wrong date, so it may not be what vouches for it."""
    vague = {
        'gmail_id': 'ramapo-02',
        'sender': 'info@ramapocountydaycamp.com',
        'subject': 'Photo gallery',
        'body': 'The Ramapo Country Day Camp photo gallery is up.',
    }
    out = _findings({'events': [_shipped_row()]},
                   emails=(ROUNDUP_EMAIL, vague))
    assert len(out) == 1 and out[0]['action'] == 'undate'


def test_the_roundup_cannot_corroborate_itself(guard_on):
    """Sep 4 IS in the round-up — it is the ECFS photo-ID line. Even
    reachable by the search, a derivative source may not be its own
    second witness for a row it never mentions."""
    out = _findings({'events': [_shipped_row()]},
                    mailbox={'1a0394d6f9da83b0': dict(ROUNDUP_EMAIL,
                                                      labels=['INBOX'])})
    assert len(out) == 1, 'a derivative source cannot vouch for itself'


# ------------------------- which class a row is in, for the flip read

def test_the_camp_row_is_not_even_mentioned_by_its_own_source():
    """The fabricated class. 'camp' and 'day' are all over a round-up, so
    the furniture has to come out or every row reads as named."""
    assert rs.distinctive_tokens('Ramapo Country Day Camp: last day') == {
        'ramapo', 'country'}
    assert rs.source_names_row(ROUNDUP_BODY,
                               'Ramapo Country Day Camp: last day') is False


def test_a_row_the_roundup_does_mention_reads_as_named():
    assert rs.source_names_row(
        ROUNDUP_BODY, 'NYC Elite Gymnastics: summer session ends') is True
    assert rs.source_names_row(ROUNDUP_BODY, 'Lucie & Jennie Playdate') is True


def _named_row():
    """A round-up-cited row the round-up DOES name. The weaker class:
    real thing, unverifiable day."""
    return {'title': 'NYC Elite Gymnastics: summer session ends',
            'date': '2026-09-04', 'gmail_id': '1a0394d6f9da83b0'}


def test_two_classes_counted_separately_in_the_shadow(guard_off, capsys):
    """Measured on the real 08/25 body against the six rows in her sent
    letter that cite it: four are not named in it at all (Ramapo, chess,
    Mattheo's birthday, Rising Ballers), two are (baseball practice, the
    Sunday Club League). The shadow has to tell those apart, because
    'would_undate=6' and 'four of these are pure fabrication' are very
    different decisions."""
    parsed = {'events': [_shipped_row(), _named_row()]}
    assert _findings(parsed) == []
    out = capsys.readouterr().out
    assert 'candidates=2' in out
    assert 'unnamed_in_source=1' in out
    assert 'named_kept=1' in out
    assert 'would_undate=1' in out, 'only the unnamed class is at risk'


def test_the_finding_carries_which_class_it_is(guard_on):
    out = _findings({'events': [_shipped_row()]})
    assert out[0]['source_named_row'] is False
    assert 'never mentions this' in out[0]['reason']


def test_the_named_but_unconfirmed_class_keeps_its_date(guard_on):
    """Founder call, 2026-08-26: do not strip this class on this ship.
    The round-up names the thing, we just cannot confirm the day — so we
    report it and leave the date alone."""
    parsed = {'events': [_named_row()]}
    assert _findings(parsed) == []
    assert parsed['events'][0]['date'] == '2026-09-04'


def test_only_the_unnamed_class_can_lose_a_date(guard_on):
    """Structural, not a threshold: a named row never reaches the
    append, so no future tuning of the search can start eating them."""
    parsed = {'events': [_shipped_row(), _named_row()]}
    out = _findings(parsed)
    assert len(out) == 1
    assert out[0]['title'] == 'Ramapo Country Day Camp: last day'
    assert all(f['source_named_row'] is False for f in out)
    oneshot_digest.apply_check_actions(parsed, out)
    assert len(parsed['events']) == 2, 'neither row may be removed'
    assert not parsed['events'][0].get('date'), 'the fabricated one goes'
    assert parsed['events'][1]['date'] == '2026-09-04', 'the named one stays'


def test_a_search_failure_keeps_even_the_unnamed_class(guard_on, capsys):
    """The last line of defence. Ramapo is the fabricated class and would
    otherwise be undated, but a search that could not run must not be
    read as a search that found nothing."""
    parsed = {'events': [_shipped_row()]}
    out = _findings(parsed, gmail=FakeGmail(
        {}, fail_list=RuntimeError('token has been expired or revoked')))
    assert out == []
    assert parsed['events'][0]['date'] == '2026-09-04'
    log = capsys.readouterr().out
    assert 'KEPT unverified' in log
    assert 'unsearchable_kept=1' in log


def test_no_gmail_connection_keeps_every_date(guard_on):
    """A caller that cannot open Gmail loses the guard, never a date."""
    parsed = {'events': [_shipped_row()]}
    assert rs.findings(parsed, [ROUNDUP_EMAIL],
                       oneshot_digest._is_store_floor, SELF,
                       user_id=None) == []
    assert parsed['events'][0]['date'] == '2026-09-04'


# -------------------------------- the channel she chose, still trusted

def test_a_forwarded_school_email_still_produces_its_event(guard_on):
    """The inverse. A parent forwarding one genuine school email is the
    deliberate channel (save@ / SMS / a Fwd: in her own mail), and
    nothing here may demote it."""
    forwarded = {
        'gmail_id': 'fwd-9f2c1a',
        'sender': 'alixgrosbard@gmail.com',
        'subject': 'Fwd: Back to School Night - September 17',
        'body': 'From: office@ecfs.org\n'
                'Back to School Night is Thursday, September 17 at 6:30pm '
                'in the Fieldston Lower gym.',
    }
    assert rs.is_roundup(forwarded, SELF) is False
    row = {'title': 'Back to School Night', 'date': '2026-09-17',
           'gmail_id': 'fwd-9f2c1a'}
    assert _findings({'events': [row]}, emails=(forwarded,)) == []


def test_a_texted_item_is_never_a_roundup(guard_on):
    """SMS arrives with an sms-<MessageSid> provenance id. Same channel,
    same trust."""
    texted = {
        'gmail_id': 'sms-SM1234',
        'sender': 'alixgrosbard@gmail.com',
        'subject': 'Photo of the camp calendar',
        'body': ROUNDUP_BODY,   # even the worst possible body
    }
    assert rs.is_roundup(texted, SELF) is False


def test_a_long_forward_from_her_own_address_is_not_a_roundup():
    """A Fwd: from her own address with a fat quoted tail hits the
    self-alias and could hit fan-out. The forward carve-out runs first."""
    fat = dict(ROUNDUP_EMAIL, gmail_id='fwd-like',
               subject='Fwd: Your Day Ahead 08/25/2026')
    assert rs.is_roundup(fat, SELF) is False


# ------------------------------------------- sources that must stay whole

def test_a_school_platform_digest_is_primary_delivery():
    """Real subject from another family the same morning. A platform
    digest IS the school's message, not a copy of one — eating it would
    silently drop the only place that message exists."""
    ps = {
        'gmail_id': 'ps-01',
        'sender': 'no-reply@parentsquare.com',
        'subject': 'Aug 24, 2026 Digest: 1 new message from South Salem '
                   'Elementary',
        'body': 'South Salem Elementary: Picture Day is Sep 9.\n'
                'Nurse: Health forms due.\n'
                'Library: Books due Friday.\n'
                'PTA: Meeting Tuesday.\n'
                'Cafeteria: New menu posted.\n'
                'Transportation: Bus routes updated.\n'
                'View email in ParentSquare. View message. View email.',
    }
    assert rs.is_roundup(ps, SELF) is False
    row = {'title': 'Picture Day', 'date': '2026-09-09', 'gmail_id': 'ps-01'}
    assert rs.findings({'events': [row]}, [ps],
                       oneshot_digest._is_store_floor, SELF) == []


def test_a_camp_platform_is_primary_delivery():
    camp = dict(ROUNDUP_EMAIL, gmail_id='cm-01',
                sender='noreply@campminder.com')
    assert rs.is_roundup(camp, SELF) is False


def test_a_school_newsletter_with_many_sections_is_not_a_roundup():
    """Fan-out alone never condemns. A real newsletter has no rolling
    brief title, no assistant disclaimer, and does not link you to your
    own inbox."""
    news = {
        'gmail_id': 'news-01',
        'sender': 'newsletter@ecfs.org',
        'subject': '*** 8/25 Newsletter - 2nd Grade ***',
        'body': 'Monday: Library day.\nTuesday: Gym shoes.\n'
                'Wednesday: Early dismissal.\nLunch: New menu.\n'
                'Reminders: Sign the form.\nSpecials: Art on Friday.\n'
                'Homework: Reading log.\n',
    }
    s = rs.roundup_signals(news, SELF)
    assert s['fanout'], 'it really does have the item count'
    assert not s['brief_subject'] and not s['assistant_marker']
    assert rs.is_roundup(news, SELF) is False


def test_a_school_daily_briefing_subject_is_not_a_roundup():
    """The blocker Claude asked us to verify. A school subject that
    happens to say 'Daily Briefing' plus weekday section labels would
    have fired under (brief_subject AND fanout) with no assistant
    marker and no inbox backlinks. That combo is no longer enough —
    a school does not link you to your own mailbox."""
    news = {
        'gmail_id': 'brief-01',
        'sender': 'newsletter@ecfs.org',
        'subject': 'Daily Briefing 08/27/2026',
        'body': 'Monday: Library day.\nTuesday: Gym shoes.\n'
                'Wednesday: Early dismissal.\nLunch: New menu.\n'
                'Reminders: Sign the form.\nSpecials: Art on Friday.\n'
                'Homework: Reading log.\n',
    }
    s = rs.roundup_signals(news, SELF)
    assert s['brief_subject'] and s['fanout'], news['subject']
    assert not s['assistant_marker'] and not s['backlinks']
    assert rs.is_roundup(news, SELF) is False


def test_our_own_letter_is_not_treated_as_a_third_party_roundup():
    ours = dict(ROUNDUP_EMAIL, gmail_id='dn-01',
                sender='digest@dailynest.io')
    assert rs.is_roundup(ours, SELF) is False


def test_a_single_item_assistant_reminder_is_not_a_roundup():
    """Superhuman-style reminders on one real thread. Vendor marker, no
    fan-out, no backlink pile."""
    rem = {
        'gmail_id': 'sh-01',
        'sender': 'reminder@superhuman.com',
        'subject': 'Reminder: Lawson-Fenning side table',
        'body': 'You asked to be reminded about this thread.',
    }
    assert rs.is_roundup(rem, SELF) is False


def test_self_alias_alone_needs_both_shape_signals():
    """A note she mailed herself with a few labelled lines is not a
    round-up. Only fan-out AND inbox backlinks together let the
    self-alias stand in for a machine signal."""
    note = {
        'gmail_id': 'note-01',
        'sender': 'alixgrosbard+notes@gmail.com',
        'subject': 'school stuff',
        'body': 'Jack: soccer cleats.\nLucie: nap mat.\nAaron: call back.\n'
                'Bank: transfer.\nCamp: forms.\nDentist: reschedule.\n',
    }
    s = rs.roundup_signals(note, SELF)
    assert s['self_alias'] and s['fanout'] and not s['backlinks']
    assert rs.is_roundup(note, SELF) is False


def test_an_unknown_account_email_never_matches_self_alias():
    """No account email in hand (a caller that could not resolve it)
    must not turn every sender into her own alias."""
    assert rs.roundup_signals(ROUNDUP_EMAIL, '')['self_alias'] is False


# ------------------------------------------- rows this may never touch

def test_a_row_from_an_original_email_is_untouched(guard_on):
    original = {
        'gmail_id': 'fs-01',
        'sender': 'southampton@fscamps.com',
        'subject': 'Camp week',
        'body': 'Basketball camp runs 9:00 AM on August 26.',
    }
    row = {'title': 'Future Stars Basketball Camp', 'date': '2026-08-26',
           'gmail_id': 'fs-01'}
    assert _findings({'events': [row]},
                     emails=(ROUNDUP_EMAIL, original)) == []


def test_an_undated_row_has_nothing_to_drop(guard_on):
    row = _shipped_row()
    row['date'] = ''
    assert _findings({'events': [row]}) == []


def test_a_stored_row_is_skipped(guard_on):
    """Store-floor dates came from 1.0's store, like every other
    detector."""
    row = _shipped_row()
    row['_from_store'] = True
    assert _findings({'events': [row]}) == []


def test_an_untraceable_row_is_left_alone(guard_on):
    """No cited email means we cannot say where the date came from, and
    silence is not evidence."""
    row = _shipped_row()
    row['gmail_id'] = ''
    assert _findings({'events': [row]}) == []


def test_no_roundup_in_the_window_means_no_findings(guard_on):
    original = {'gmail_id': 'x1', 'sender': 'office@ecfs.org',
                'subject': 'Picture day', 'body': 'Picture day Sep 9.'}
    assert _findings({'events': [_shipped_row()]}, emails=(original,)) == []


# ---------------------------------------------------- the flag is a flag

def test_off_finds_nothing(guard_off):
    assert _findings({'events': [_shipped_row()]}) == []


def test_off_still_says_what_it_would_have_done(guard_off, capsys):
    """Read before you flip. OFF changes no letter bytes but sizes the
    class, the same as the camp-milestone and membership-org shadows."""
    parsed = {'events': [_shipped_row()]}
    assert _findings(parsed) == []
    out = capsys.readouterr().out
    assert 'SHADOW' in out
    assert 'roundups=1' in out
    assert 'candidates=1' in out
    assert 'would_undate=1' in out
    assert parsed['events'][0]['date'] == '2026-09-04', \
        'shadow must not touch the row'


def test_off_is_silent_when_there_is_nothing_to_say(guard_off, capsys):
    original = {'gmail_id': 'x1', 'sender': 'office@ecfs.org',
                'subject': 'Picture day', 'body': 'Picture day Sep 9.'}
    assert _findings({'events': [_shipped_row()]}, emails=(original,)) == []
    assert 'roundup-source' not in capsys.readouterr().out


# ------------------------------------------------------------- plumbing

@pytest.fixture
def searchable(monkeypatch):
    """Let the guard reach a mailbox through the same door production
    uses — `roundup_corroboration.open_gmail(user_id)` — so these tests
    prove the wiring, not a bypass of it."""
    import roundup_corroboration as rc
    monkeypatch.setattr(rc, 'open_gmail', lambda _uid: FakeGmail({}))


def test_wired_into_the_detector_registry(guard_on, searchable):
    out = oneshot_digest.roundup_source_findings(
        {'events': [_shipped_row()]}, [ROUNDUP_EMAIL], SELF,
        user_id='u-1')
    assert len(out) == 1 and out[0]['action'] == 'undate'


def test_the_registry_passes_the_user_through(guard_on, monkeypatch):
    """Without a user id the search cannot open Gmail, so the wiring at
    the call site is load-bearing. Pinned because dropping it degrades
    silently into "never strips anything"."""
    import roundup_corroboration as rc
    seen = {}
    monkeypatch.setattr(rc, 'open_gmail',
                        lambda uid: seen.setdefault('uid', uid) and None)
    oneshot_digest.roundup_source_findings(
        {'events': [_shipped_row()]}, [ROUNDUP_EMAIL], SELF, user_id='u-42')
    assert seen.get('uid') == 'u-42'


def test_wrapper_fails_open_on_bad_input(guard_on):
    assert oneshot_digest.roundup_source_findings(None, None, None) == []


def test_undate_is_a_safe_action():
    """A finding this guard emits may never remove a row."""
    assert 'undate' in oneshot_digest.CHECK_SAFE_ACTIONS


def test_it_does_not_fight_the_camp_milestone_guard(guard_on, monkeypatch,
                                                   searchable):
    """Both guards see the anchor row and both say undate. Applying
    both leaves one row with no date — no double action, no argument."""
    monkeypatch.setenv('ONESHOT_CAMP_MILESTONE_EVIDENCE', '1')
    children = [{'name': 'Jack', 'camp': 'Ramapo Country Day Camp'}]
    parsed = {'events': [_shipped_row()], 'action_items': []}
    flags = oneshot_digest.camp_milestone_unevidenced_findings(
        parsed, children, [ROUNDUP_EMAIL])
    flags += oneshot_digest.roundup_source_findings(
        parsed, [ROUNDUP_EMAIL], SELF, user_id='u-1')
    assert len(flags) == 2
    assert {f['action'] for f in flags} == {'undate'}
    oneshot_digest.apply_check_actions(parsed, flags)
    assert len(parsed['events']) == 1
    assert not parsed['events'][0].get('date')


def test_the_explicit_date_helper_is_public_and_strict():
    """We borrowed date_provenance's strict half rather than writing a
    second date matcher."""
    import date_provenance as dp
    assert dp.states_date_explicitly('2026-09-04', 'due Fri, Sep 4 please')
    assert dp.states_date_explicitly('2026-09-14', 'September 14, 2026')
    assert not dp.states_date_explicitly('2026-09-04', 'due this Friday')
    assert not dp.states_date_explicitly('2026-09-04', '')
    assert not dp.states_date_explicitly('', 'Sep 4')


def test_flag_is_registered_for_admin_flags():
    src = open(
        os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'web_server.py'),
        encoding='utf-8').read()
    assert "('ROUNDUP_NOT_A_SOURCE', 'bool', None)" in src
    assert "('ROUNDUP_NEVER_EVIDENCE', 'bool', 'ROUNDUP_NOT_A_SOURCE')" in src


# ------------------------------------- the payoff, in rendered HTML bytes

def test_rendered_html_loses_the_friday_and_the_calendar_prefill(guard_on):
    """The whole point: no fake Friday, and no calendar link carrying
    it. Renders through the real DigestSender the 2.0 letter uses."""
    import shutil
    import sys
    import tempfile
    from datetime import datetime
    from unittest.mock import MagicMock

    sys.path.insert(0, os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    from database import Database
    from digest_sender import DigestSender

    tmp = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(tmp, 'roundup_source.db'))
        uid = db.create_user(SELF, 'g-rs', 'Alix')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._use_v2_layout = True
        s._oneshot_read_only = True
        s._render_variant = 'new'
        s._force_layout_refresh = True
        s._force_todo_surface = True
        s._force_static_digest_body = True
        s._v2_local_now_cache = datetime(2026, 8, 26, 7, 0)

        def _html(parsed):
            return s._generate_html_v2(parsed, 'Alix')

        before = _html({'summary': '', 'events': [_shipped_row()],
                        'action_items': [], 'coming_up': []})
        assert 'Ramapo Country Day Camp: last day' in before
        assert 'Sep 4' in before
        assert 'dates=2026' in before, 'this is the prefill she could tap'

        parsed = {'summary': '', 'events': [_shipped_row()],
                  'action_items': [], 'coming_up': []}
        oneshot_digest.apply_check_actions(parsed, _findings(parsed))
        after = _html(parsed)

        assert 'Ramapo Country Day Camp: last day' in after, \
            'the row must still be in the letter'
        assert 'Sep 4' not in after, 'the invented Friday must be gone'
        assert 'dates=2026' not in after, \
            'the calendar link must not prefill a date no email states'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------- named claims are not evidence either

def _theme_day_row():
    """The row as it led her Thursday 2026-08-27 letter."""
    return {
        'title': 'Ramapo Country Day Camp: Theme Day',
        'date': '2026-08-27',
        'child': 'Lucie',
        'gmail_id': 'theme-day-cc-0827',
    }


def test_the_theme_day_line_is_a_named_claim():
    """The hole: 'theme' is distinctive, the round-up says Theme Day,
    so source_names_row is True and ROUNDUP_NOT_A_SOURCE keeps the
    date. Ramapo never has to appear."""
    assert 'theme day' in THEME_DAY_BODY.lower()
    assert 'ramapo' not in THEME_DAY_BODY.lower()
    assert rs.source_names_row(
        THEME_DAY_BODY, 'Ramapo Country Day Camp: Theme Day') is True
    assert rs.is_roundup(THEME_DAY_EMAIL, SELF) is True


def test_named_theme_day_keeps_its_date_on_the_old_flag(guard_on):
    """Pin the live bug: parent flag on, stronger flag off, Lucie
    still has Theme Day on Thursday."""
    parsed = {'events': [_theme_day_row()], 'action_items': []}
    assert _findings(parsed, emails=(THEME_DAY_EMAIL,)) == []
    assert parsed['events'][0]['date'] == '2026-08-27'
    assert parsed['events'][0]['child'] == 'Lucie'


def test_named_theme_day_loses_date_and_kid(never_on):
    """The payoff. Row stays. Thursday goes. Lucie pill goes."""
    parsed = {'events': [_theme_day_row()], 'action_items': []}
    out = _findings(parsed, emails=(THEME_DAY_EMAIL,))
    actions = {f['action'] for f in out}
    assert actions == {'undate', 'relabel'}
    assert all(f['source_named_row'] is True for f in out)
    oneshot_digest.apply_check_actions(parsed, out)
    row = parsed['events'][0]
    assert len(parsed['events']) == 1, 'the row must never be removed'
    assert row['title'] == 'Ramapo Country Day Camp: Theme Day'
    assert not row.get('date')
    assert not row.get('child')
    assert row.get('_check_undated')
    assert row.get('_check_relabelled')


def test_never_evidence_off_parent_on_is_the_old_named_keep(guard_on):
    """OFF of the new flag is byte-identical to today's named-kept
    class, including the gymnastics row already in this file."""
    parsed = {'events': [_named_row()]}
    assert _findings(parsed) == []
    assert parsed['events'][0]['date'] == '2026-09-04'


def test_never_evidence_without_parent_is_a_noop(monkeypatch):
    """Chained in code: flipping only the child changes nothing."""
    monkeypatch.delenv('ROUNDUP_NOT_A_SOURCE', raising=False)
    monkeypatch.setenv('ROUNDUP_NEVER_EVIDENCE', '1')
    assert rs.never_evidence_enabled() is False
    parsed = {'events': [_theme_day_row()], 'action_items': []}
    assert _findings(parsed, emails=(THEME_DAY_EMAIL,)) == []
    assert parsed['events'][0]['date'] == '2026-08-27'
    assert parsed['events'][0]['child'] == 'Lucie'


def test_a_named_real_date_is_still_kept(never_on, capsys):
    """Corroboration still wins. A camp email that states Theme Day
    on the 27th keeps Lucie's date and her pill."""
    original = {
        'gmail_id': 'ramapo-theme-01',
        'sender': 'info@ramapocountydaycamp.com',
        'subject': 'Thursday Theme Day',
        'body': 'Ramapo Country Day Camp Theme Day is Thursday, August 27.',
    }
    parsed = {'events': [_theme_day_row()], 'action_items': []}
    out = _findings(parsed, emails=(THEME_DAY_EMAIL, original))
    assert out == []
    assert parsed['events'][0]['date'] == '2026-08-27'
    assert parsed['events'][0]['child'] == 'Lucie'
    assert 'date kept' in capsys.readouterr().out


def test_forwarded_roundup_is_still_trusted_under_never_evidence(never_on):
    """Question 3, pinned: a parent forwarding the CC brief to us is
    the channel she chose. Nothing here may demote it."""
    forwarded = dict(
        THEME_DAY_EMAIL, gmail_id='fwd-theme-day',
        subject='Fwd: Your Day Ahead 08/27/2026')
    assert rs.is_roundup(forwarded, SELF) is False
    row = _theme_day_row()
    row['gmail_id'] = 'fwd-theme-day'
    parsed = {'events': [row], 'action_items': []}
    assert _findings(parsed, emails=(forwarded,)) == []
    assert parsed['events'][0]['date'] == '2026-08-27'
    assert parsed['events'][0]['child'] == 'Lucie'


def test_unnamed_ramapo_still_undates_under_never_evidence(never_on):
    """The stronger flag is a superset: the fabricated unnamed class
    still loses its date, and now loses the kid pill too."""
    parsed = {'events': [_shipped_row()], 'action_items': []}
    out = _findings(parsed)
    assert {f['action'] for f in out} == {'undate', 'relabel'}
    oneshot_digest.apply_check_actions(parsed, out)
    assert not parsed['events'][0].get('date')
    assert not parsed['events'][0].get('child')
