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


@pytest.fixture
def guard_off(monkeypatch):
    monkeypatch.delenv('ROUNDUP_NOT_A_SOURCE', raising=False)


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


def test_fambot_digest_is_recognised_as_a_machine_roundup():
    """Catches a Fambot daily digest becoming evidence for family facts."""
    email = {
        'gmail_id': 'fambot-summary',
        'sender': 'Fambot <fambot@fambot.com>',
        'subject': 'jason, your daily digest has arrived',
        'body': (
            'Here is your Fambot daily digest.\n'
            '**School:** Review the attendance policy.\n'
            '**Sports:** Submit the KHSAA physical.\n'
            '**Medical:** Monitor the measles exposure.\n'
            '**Forms:** Confirm the MMR vaccination status.\n'
            '**Schedule:** Practice moved to Thursday.\n'
            '**Supplies:** Bring the required uniform.\n'
        ),
    }
    assert rs.is_roundup(email, 'jmorrow@gmail.com') is True


# Every vendor domain we know. A school newsletter naming ANY of them in
# prose is ordinary mail: "sign up at X", "we use X". Parametrised on
# purpose -- the first cut of this guard only proved the case for the one
# vendor being added that day, and passed while the other nine were live
# false positives.
@pytest.mark.parametrize('vendor', [
    'fambot.com', 'usemotion.com', 'reclaim.ai', 'shortwave.com',
    'sunsama.com', 'superhuman.com', 'mem.ai', 'spoke.ai', 'friday.app',
])
def test_school_newsletter_naming_a_vendor_domain_stays_primary(vendor):
    """A vendor mention in school prose cannot delete the whole source.

    The body carries the FULL domain and six section headings, which on
    its own clears MIN_FANOUT_ITEMS. Fan-out is reachable by real school
    mail (see its note), so the machine half has to come from the From
    header, not from prose."""
    email = {
        'gmail_id': f'school-mentions-{vendor}',
        'sender': 'PTA <news@ps198.org>',
        'subject': 'Family technology night',
        'body': (
            f'Sign up for family tools at https://{vendor}/signup before '
            'Friday.\n'
            '**Monday:** Family assembly.\n'
            '**Tuesday:** Picture day.\n'
            '**Wednesday:** Soccer practice.\n'
            '**Thursday:** Ballet rehearsal.\n'
            '**Friday:** Return the permission form.\n'
            '**Saturday:** Bring school supplies.\n'
        ),
    }
    assert rs.is_roundup(email, 'parent@example.com') is False


def test_relayed_vendor_digest_with_https_footer_is_still_condemned():
    """A URL in a relayed assistant footer is the weak vendor signal.

    The classifier must read the host inside ``https://fambot.com`` without
    promoting a bare vendor mention to strong authorship.  The two existing
    shape signals still have to agree before the source is excluded.
    """
    email = {
        'gmail_id': 'relayed-fambot-summary',
        'sender': 'Parent relay <parent@example.com>',
        'subject': 'Your daily digest has arrived',
        'body': (
            '**School:** Review the attendance policy.\n'
            '**Sports:** Submit the KHSAA physical.\n'
            '**Medical:** Monitor the measles exposure.\n'
            '**Forms:** Confirm the MMR vaccination status.\n'
            '**Schedule:** Practice moved to Thursday.\n'
            '**Supplies:** Bring the required uniform.\n'
            'Open your sources at https://fambot.com/account.\n'
            '[View email](https://mail.google.com/mail/u/0/#inbox/msg-1)\n'
            '[View email](https://mail.google.com/mail/u/0/#inbox/msg-2)\n'
            '[View email](https://mail.google.com/mail/u/0/#inbox/msg-3)\n'
        ),
    }

    assert rs.is_roundup(email, 'parent@example.com') is True


@pytest.mark.parametrize('vendor', [
    'fambot.com', 'usemotion.com', 'reclaim.ai', 'shortwave.com',
    'sunsama.com', 'superhuman.com', 'mem.ai', 'spoke.ai', 'friday.app',
])
def test_a_digest_actually_sent_by_a_vendor_is_still_condemned(vendor):
    """The other half: from the vendor's own domain, it is a round-up."""
    email = {
        'gmail_id': f'digest-from-{vendor}',
        'sender': f'Assistant <digest@{vendor}>',
        'subject': 'your daily digest has arrived',
        'body': (
            '**School:** Review the attendance policy.\n'
            '**Sports:** Submit the KHSAA physical.\n'
            '**Medical:** Monitor the measles exposure.\n'
            '**Forms:** Confirm the MMR vaccination status.\n'
            '**Schedule:** Practice moved to Thursday.\n'
            '**Supplies:** Bring the required uniform.\n'
        ),
    }
    assert rs.is_roundup(email, 'jmorrow@gmail.com') is True


_SCHOOL_SHAPE = '\n'.join(
    f'**{d}:** Something happens.' for d in
    ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'))
_MAILBOX_BACKLINKS = '\n'.join(
    f'https://mail.google.com/mail/u/0/#inbox/abc{i}' for i in range(5))


def test_a_relayed_vendor_digest_is_still_condemned():
    """A vendor domain in the BODY is ambiguous authorship, so it is
    scored like `self_alias`: it counts only when BOTH shape signals
    fire. A digest relayed from another address still links back into
    the parent's own mailbox, so it is caught."""
    email = {
        'gmail_id': 'relayed',
        'sender': 'Digest <no-reply@mailer.example>',
        'subject': 'Your daily digest',
        'body': (f'Your daily digest.\n{_SCHOOL_SHAPE}\n'
                 f'{_MAILBOX_BACKLINKS}\nManage at fambot.com'),
    }
    assert rs.is_roundup(email, 'parent@example.com') is True


def test_a_school_newsletter_naming_a_vendor_needs_backlinks_too():
    """The same weak signal must NOT condemn on fan-out alone: six
    section headings is ordinary school mail (see MIN_FANOUT_ITEMS)."""
    email = {
        'gmail_id': 'school-only',
        'sender': 'PTA <news@ps198.org>',
        'subject': 'Family technology night',
        'body': f'Sign up at fambot.com.\n{_SCHOOL_SHAPE}',
    }
    assert rs.is_roundup(email, 'parent@example.com') is False
    assert rs.roundup_signals(email, 'parent@example.com')['fanout'] is True


def test_an_assistant_footer_fingerprint_still_counts_from_body():
    """The anchor round-up (Google Labs CC) was sent from a plus-alias of
    the parent's OWN address and only identified itself in a footer, so
    fingerprints must stay readable in body text."""
    email = {
        'gmail_id': 'labs-cc',
        'sender': 'alix+cc@gmail.com',
        'subject': 'Your Day Ahead 08/25/2026',
        'body': (
            '**Playdate:** Saturday.\n'
            '**Medical:** Dr Klein.\n'
            '**Amazon:** Order arrives.\n'
            '**ECFS:** Submit photos.\n'
            '**Zara:** Return window.\n'
            '**Jack:** Baseball practice.\n'
            'CC is an experimental AI productivity agent and can make '
            'mistakes, so double-check it. For support/feedback, contact '
            'labs-cc-support@google.com'
        ),
    }
    assert rs.is_roundup(email, 'alix@gmail.com') is True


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
        machine = s['brief_subject'] or s['assistant_marker']
        slow = bool((machine and (s['fanout'] or s['backlinks']))
                    or (s['self_alias'] and s['fanout'] and s['backlinks']))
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


# Thursday 2026-08-27: CC named Theme Day today. That is the remainder
# class, not the unnamed Ramapo-last-day class. Flipping the guard does
# not undate it. Gmail snippet alone is enough to name it — the
# pipeline's source index is sender+subject+body+snippet, not HTML.
_THU_CC_SNIPPET = (
    "Prepare and pack a themed outfit for Lucie's Ramapo Camp Theme Day "
    "today, Thursday, August 27th"
)
# Shape from the real 08/27 HTML (html2text + backlinks). The Gmail
# plain-text part of this message is the literal '...'; snippet +
# converted HTML are what the pipeline actually indexes.
_THU_CC_BODY = (
    "\U0001f44b Happy Thursday, Alix! Here's your daily brief.\n\n"
    f"  * 5 min {_THU_CC_SNIPPET} "
    f"[\U0001f517 View instructions]({_BACKLINK})\n"
    "  * Today \u2022 9:00 AM \u2022 **Future Stars Basketball Camp** "
    f"(6h) for Jack [\U0001f517 View event]({_BACKLINK})\n"
    "  * **Zoe (Andrea Mana):** 3rd Grade Parent Orientation "
    f"[\U0001f517 View digest]({_BACKLINK})\n"
    "  * **Oscar:** Open House at Gray Middle School "
    f"[\U0001f517 View digest]({_BACKLINK})\n"
    "  * **Keza:** FSCA Student Committee Kick-off "
    f"[\U0001f517 View email]({_BACKLINK})\n"
    "\nCC Calendar Updates\n\n"
    "  * **New:** Last Day of Ramapo Country Day Camp \u2014 "
    f"September 4, 2026 \u00b7 [\U0001f517 Source email]({_BACKLINK})\n"
    "\nCC - Google Labs\n"
)
_THU_CC_EMAIL = {
    'gmail_id': '1a042e121870833b',
    'sender': 'alixgrosbard+cc@gmail.com',
    'subject': '\U0001f48c Your Day Ahead 08/27/2026',
    'date': '2026-08-27',
    'body': _THU_CC_BODY,
    'snippet': _THU_CC_SNIPPET,
}


def _theme_day_row():
    return {
        'title': 'Ramapo Country Day Camp: Theme Day',
        'date': '2026-08-27',
        'child': 'Lucie',
        'gmail_id': '1a042e121870833b',
    }


def test_thursday_cc_is_a_roundup():
    assert rs.is_roundup(_THU_CC_EMAIL, SELF) is True


def test_theme_day_is_named_from_the_gmail_snippet_alone():
    """Even if the plain-text part is the literal '...', the snippet
    names Ramapo + Theme, so this is remainder, not fabrication.
    source_text_index is sender+subject+body+snippet (not HTML)."""
    assert rs.distinctive_tokens('Ramapo Country Day Camp: Theme Day') == {
        'ramapo', 'country', 'theme'}
    assert rs.source_names_row(_THU_CC_SNIPPET,
                               'Ramapo Country Day Camp: Theme Day') is True
    from camp_milestone_evidence import source_text_index
    stub = dict(_THU_CC_EMAIL, body='...',
                gmail_id='snippet-only')
    idx = source_text_index([stub])
    assert rs.source_names_row(
        idx['snippet-only'],
        'Ramapo Country Day Camp: Theme Day') is True


def test_flipping_the_guard_does_not_undate_named_theme_day(guard_on, capsys):
    """Alix's Thursday letter. Claude's rec was flip-and-Theme-Day-loses-
    its-today-date. The row's own source names it, so named_kept, undate
    stays 0. The follow-up is exclude round-ups from gather, not this
    flag."""
    parsed = {'events': [_theme_day_row()]}
    out = _findings(parsed, emails=(_THU_CC_EMAIL,))
    log = capsys.readouterr().out
    assert out == []
    assert parsed['events'][0]['date'] == '2026-08-27'
    assert 'named_kept=1' in log
    assert 'undate=0' in log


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
    assert ("('ROUNDUP_NEVER_EVIDENCE', 'bool', "
            "'ROUNDUP_NOT_A_SOURCE')") in src
    assert "('MISSING_DATES_W0', 'bool', None)" in src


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
