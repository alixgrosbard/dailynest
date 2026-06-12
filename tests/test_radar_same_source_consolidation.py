"""Defect 4, NEW engine (2026-06-11 10 PM founder test send): the radar
resolver's honoree consolidation left same-email party leftovers
UNCONSOLIDATED in Today, because they carry no honoree key anywhere:

  "Event at The Dalton School - PE Center, 200 E 87th St"  (kid-less,
      DESC-LESS — nothing names the honoree, so the honoree fold can't
      even consider it)
  "Note: siblings cannot be accommodated at the party due to class size
      constraints"
  DUE  "Reply to indicate whether you will use the drop-off option"

Contract (consolidate_same_source_items): a same-source same-day bucket
of ACTIVE items runs through the SHARED one-thing classifier
(logistics_grouping.classify_same_source_bucket — never forked). A
one-thing bucket merges into its anchor: each absorbed item's full title
becomes a facet (provenance kept via 'nest' obs links), kids union,
absorbed items dismissed with status_reason='folded_into:<anchor>'
(recoverable, never deleted). Distinct piles are left alone (the brief's
source banner handles display). Works with NO honoree keys at all.
"""
import uuid

import pytest

from radar_resolver import (
    consolidate_same_source_items,
    resolve_run,
)

TODAY = '2026-06-10'
DAY = '2026-06-11'

ANCHOR_TITLE = "Benny's 7th Birthday Party"
VENUE = "Event at The Dalton School - PE Center, 200 E 87th St"
SIBLINGS = ("Note: siblings cannot be accommodated at the party due to "
            "class size constraints")
DROPOFF = "Reply to indicate whether you will use the drop-off option"


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-radar-2", "Parent")


def _items(db, user_id, status=None):
    return db.get_radar_items_for_user(user_id, status=status)


def _seed(db, user_id, title, date=DAY, kid=None, source='em-invite',
          desc=None, kind='dated', time=None):
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id=item_id, user_id=user_id, kind=kind,
                      title=title, date=date, time=time,
                      kids=[kid] if kid else None, description=desc)
    obs_id = uuid.uuid4().hex
    db.add_observation(obs_id=obs_id, user_id=user_id,
                       source_email_id=source, doc_ref='body',
                       extracted={'title': title}, spans=None,
                       parse_version=1)
    db.add_obs_link(link_id=uuid.uuid4().hex, obs_id=obs_id,
                    item_id=item_id, decision='new_item', confidence=1.0,
                    decided_by='deterministic', guard_verdict=None)
    return item_id


def _seed_observed_leftovers(db, user_id, with_anchor=True):
    ids = {}
    if with_anchor:
        ids['anchor'] = _seed(db, user_id, ANCHOR_TITLE, kid='Jack',
                              time='10:30 AM')
    ids['venue'] = _seed(db, user_id, VENUE)              # kid-less, desc-less
    ids['siblings'] = _seed(db, user_id, SIBLINGS)
    ids['dropoff'] = _seed(db, user_id, DROPOFF, kind='deadline')
    return ids


def test_keyless_leftovers_merge_into_the_anchor(temp_db, user):
    ids = _seed_observed_leftovers(temp_db, user)
    folds, absorbed = consolidate_same_source_items(temp_db, user, TODAY)
    assert folds == 1
    assert absorbed == 3
    active = _items(temp_db, user, status='active')
    assert len(active) == 1
    parent = active[0]
    assert parent['item_id'] == ids['anchor']
    texts = ' || '.join((f.get('text') or '') for f in (parent['facets'] or []))
    assert 'siblings cannot be accommodated' in texts
    assert 'drop-off option' in texts
    assert 'Dalton School' in texts
    dismissed = _items(temp_db, user, status='dismissed')
    assert len(dismissed) == 3
    assert all(d['status_reason'] == f"folded_into:{parent['item_id']}"
               for d in dismissed)


def test_facets_carry_nest_provenance(temp_db, user):
    ids = _seed_observed_leftovers(temp_db, user)
    consolidate_same_source_items(temp_db, user, TODAY)
    links = temp_db.get_obs_links_for_item(ids['anchor'])
    nest_obs = {l['obs_id'] for l in links if l['decision'] == 'nest'}
    assert len(nest_obs) == 3


def test_no_anchor_at_all_still_one_row(temp_db, user):
    """Even with NO named party item (no honoree key anywhere in the
    bucket), one email's same-day pile becomes one row."""
    _seed_observed_leftovers(temp_db, user, with_anchor=False)
    folds, absorbed = consolidate_same_source_items(temp_db, user, TODAY)
    assert folds == 1
    assert absorbed == 2
    assert len(_items(temp_db, user, status='active')) == 1


def test_idempotent(temp_db, user):
    _seed_observed_leftovers(temp_db, user)
    consolidate_same_source_items(temp_db, user, TODAY)
    snap = [(i['title'], tuple(sorted((f.get('text') or '')
                                      for f in (i['facets'] or []))))
            for i in _items(temp_db, user, status='active')]
    folds, absorbed = consolidate_same_source_items(temp_db, user, TODAY)
    assert (folds, absorbed) == (0, 0)
    snap2 = [(i['title'], tuple(sorted((f.get('text') or '')
                                       for f in (i['facets'] or []))))
             for i in _items(temp_db, user, status='active')]
    assert snap2 == snap


def test_distinct_events_pile_is_left_alone(temp_db, user):
    """A school email with several DISTINCT events must NOT merge — the
    brief's source banner is the display answer, not consolidation."""
    _seed(temp_db, user, "Bake sale table opens at the gym entrance",
          source='em-fair')
    _seed(temp_db, user, "Dunk tank fundraiser behind the cafeteria",
          source='em-fair')
    _seed(temp_db, user, "Silent auction closes in the library",
          source='em-fair')
    folds, absorbed = consolidate_same_source_items(temp_db, user, TODAY)
    assert (folds, absorbed) == (0, 0)
    assert len(_items(temp_db, user, status='active')) == 3


def test_different_source_emails_never_bucket(temp_db, user):
    _seed(temp_db, user, ANCHOR_TITLE, kid='Jack', source='em-invite')
    _seed(temp_db, user, SIBLINGS, source='em-other')
    folds, absorbed = consolidate_same_source_items(temp_db, user, TODAY)
    assert (folds, absorbed) == (0, 0)


def test_different_days_never_bucket(temp_db, user):
    _seed(temp_db, user, ANCHOR_TITLE, kid='Jack', date=DAY)
    _seed(temp_db, user, SIBLINGS, date='2026-06-13')
    folds, absorbed = consolidate_same_source_items(temp_db, user, TODAY)
    assert (folds, absorbed) == (0, 0)


def test_other_kids_items_never_fold(temp_db, user):
    """Disjoint kid sets are the split signal — another kid's item from the
    same email stays separate even when the bucket folds."""
    anchor_id = _seed(temp_db, user, "Jack's swim meet warm-up", kid='Jack',
                      source='em-swim')
    _seed(temp_db, user, "Bring a towel and a snack for the swim meet",
          kid='Jack', source='em-swim')
    lucie_id = _seed(temp_db, user,
                     "Have Lucie bring goggles for the swim meet",
                     kid='Lucie', source='em-swim')
    consolidate_same_source_items(temp_db, user, TODAY)
    active_ids = {i['item_id'] for i in _items(temp_db, user, status='active')}
    assert lucie_id in active_ids, "Lucie's row must never fold into Jack's"
    assert anchor_id in active_ids


def test_runs_inside_resolve_run(temp_db, user):
    """End-to-end: the pass is wired into resolve_run after the honoree +
    deadline-twin folds."""
    parsed = {
        'events': [
            {'title': ANCHOR_TITLE, 'date': DAY, 'child': 'Jack',
             'source_email_id': 'em-invite', 'time': '10:30 AM'},
            {'title': VENUE, 'date': DAY, 'source_email_id': 'em-invite'},
            {'title': SIBLINGS, 'date': DAY, 'source_email_id': 'em-invite'},
        ],
        'action_items': [
            {'task': DROPOFF, 'deadline': DAY, 'child': 'Jack',
             'source_email_id': 'em-invite'}],
    }
    s = resolve_run(temp_db, user, "parent@example.com", parsed, TODAY)
    assert 'source_folds' in s
    active = _items(temp_db, user, status='active')
    assert len(active) == 1, [a['title'] for a in active]
