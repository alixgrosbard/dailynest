"""The fixture corpus for the promotion-gate byte-identity proof.

Kept in ONE module so the identical case can be run against the pre-change
tree (to capture the checked-in snapshot) and against the branch.

Covers all four kid-bearing item kinds and all four `_child_model_raw`
classes: blank / unknown / family / a real name.

Dates are absolute and the caller pins `as_of_date`, so the snapshot does not
rot the way the activity-routing bench specimens did.
"""

AS_OF = '2026-08-09'

KIDS = [
    {'name': 'Luca', 'school': 'Ethical Culture Fieldston School',
     'activities': ['tennis'], 'camp': 'Camp Birchwood', 'grade': 2},
    {'name': 'Charles', 'school': 'Brownstone School',
     'activities': ['ballet'], 'camp': 'Camp Birchwood', 'grade': 5},
]

_SENDER = 'Fieldston News <news@ecfs.org>'


def build_case():
    """Returns (all_results, emails). Fresh objects on every call."""
    emails = [{
        'id': 'gm-1',
        'threadId': 'th-1',
        'subject': 'Fieldston Art Show and tennis clinic',
        'sender': _SENDER,
        'body': 'Fieldston Art Show is on August 20. Ballet recital Aug 21.',
        'date': '2026-08-09',
    }]

    def base(**over):
        d = {'gmail_id': 'gm-1', 'thread_id': 'th-1',
             'source_sender': _SENDER,
             'source_subject': 'Fieldston Art Show and tennis clinic',
             'source_subject_full': 'Fieldston Art Show and tennis clinic'}
        d.update(over)
        # What claude_parser's batch stitch loop stamps in production, written
        # as a literal so this SAME fixture module runs against the pre-change
        # tree (where stamp_attribution_provenance does not exist). On that
        # tree it is an inert extra key, stripped from the snapshot with every
        # other underscore key -- which is precisely the claim under test.
        d['_child_model_raw'] = str(d.get('child', '') or '').strip()
        return d

    events = [
        # model said NOTHING
        base(title='Fieldston Art Show', date='2026-08-20',
             start_time='18:00', description='All families welcome.'),
        # model ABSTAINED
        base(title='Fieldston Fall Picnic', date='2026-08-22',
             start_time='12:00', child='Unknown', description=''),
        # model said Family
        base(title='Brownstone School Open House', date='2026-08-23',
             start_time='09:00', child='Family', description=''),
        # model named a kid
        base(title='Ballet recital', date='2026-08-21', start_time='17:00',
             child='Charles', description=''),
    ]
    action_items = [
        base(task='Return the Fieldston media consent form',
             deadline='2026-08-18', urgency='normal'),
        base(task='Pay the Fieldston tennis clinic fee of $35.00',
             deadline='2026-08-19', urgency='normal', child='Unknown'),
        base(task='Sign up for the Brownstone book fair shift',
             deadline='2026-08-20', urgency='normal', child='Family'),
        base(task='Pack ballet shoes', deadline='2026-08-21',
             urgency='normal', child='Charles'),
    ]
    schedule_changes = [
        base(change='Early dismissal at Fieldston', date='2026-08-24'),
        base(change='Brownstone late start', date='2026-08-25',
             child='Unknown'),
        base(change='Camp Birchwood bus delayed', date='2026-08-26',
             child='Family'),
        base(change='Ballet class moved to Thursday', date='2026-08-27',
             child='Charles'),
    ]
    items_to_bring = [
        base(item='Water bottle for the Fieldston field day',
             date='2026-08-20'),
        base(item='Sunscreen for Camp Birchwood', date='2026-08-21',
             child='Unknown'),
        base(item='A dish for the Brownstone potluck', date='2026-08-22',
             child='Family'),
        base(item='Ballet leotard', date='2026-08-23', child='Charles'),
    ]

    all_results = {
        'events': events,
        'action_items': action_items,
        'schedule_changes': schedule_changes,
        'items_to_bring': items_to_bring,
        'entities': [],
        'kid_profile_signals': [],
        'class_life': [],
        'media_links': [],
        'notable_announcements': [],
        'recap_magazine_headline': '',
    }
    return all_results, emails
