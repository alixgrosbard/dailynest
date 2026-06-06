"""Event consolidation (2026-06-05). Step 2: grouping + survivor selection.

Group rows that describe ONE real-world event into a single group, then pick one
rich survivor (kid-set = union, date = resolve_event_date). The carve-out from the
blanket camp-collapse exemption is SCOPED: camp rows merge only when they share a
date (the first-day pile), so different-date theme days (Water Day vs Wacky Day)
stay separate -- exactly what the camp exemption protects.
"""
from event_consolidation import group_events, select_survivor


def _e(title, child='Family', date='2026-06-29', sender='', desc='',
       act='', created='2026-06-04 00:00:00'):
    return {'title': title, 'child': child, 'child_name': child,
            'start_time': date, 'sender': sender, 'description': desc,
            'activity_type': act, 'created_at': created}


RAMAPO = 'info@ramapo.campminder.com'


def test_ramapo_first_day_six_rows_one_group():
    # One real thing (camp starts 6/29), six rows across kids + facets. Same camp
    # sender + same date -> one group.
    rows = [
        _e('Jack and Lucie - Ramapo Summer Camp', child='Family', sender=RAMAPO),
        _e('Ramapo Country Day Camp', child='Family', sender=RAMAPO),
        _e('Lucie - Ramapo Camp starts', child='Lucie', sender=RAMAPO),
        _e('Camp bus 13', child='Jack', sender=RAMAPO),
        _e('Bring: 2 bathing suits, 2 towels', child='Family', sender=RAMAPO),
        _e('Bring: sunscreen, water bottle', child='Lucie', sender=RAMAPO),
    ]
    groups = group_events(rows)
    assert len(groups) == 1
    assert len(groups[0]) == 6


def test_russell_three_rescans_one_group_earliest_date():
    # Same Paperless Post invite re-scanned 3x, date drifts -> one group, survivor
    # keeps the first-seen date (6/4), not the drifted 6/6 / 6/7.
    pp = 'invites@paperlesspost.com'
    rows = [
        _e("Russell's 7th Birthday Party", child='Family', date='2026-06-04',
           sender=pp, created='2026-06-04 04:15:59'),
        _e("Russell's 7th Birthday Party Reminder", child='Family', date='2026-06-06',
           sender=pp, created='2026-06-04 15:59:06'),
        _e("Russell's 7th Birthday Party Reminder", child='Family', date='2026-06-07',
           sender=pp, created='2026-06-04 20:12:55'),
    ]
    groups = group_events(rows)
    assert len(groups) == 1
    assert select_survivor(groups[0])['start_time'][:10] == '2026-06-04'


def test_theme_days_stay_separate():
    # Two camp theme days, same sender, DIFFERENT dates -> NEVER merged.
    rows = [
        _e('Water Day', child='Jack', date='2026-07-01', sender=RAMAPO),
        _e('Wacky Hat Day', child='Jack', date='2026-07-08', sender=RAMAPO),
    ]
    groups = group_events(rows)
    assert len(groups) == 2


def test_survivor_unions_kids_to_family():
    rows = [
        _e('Ramapo Country Day Camp', child='Jack', sender=RAMAPO),
        _e('Ramapo Country Day Camp', child='Lucie', sender=RAMAPO),
    ]
    survivor = select_survivor(group_events(rows)[0])
    assert survivor['child'] == 'Family'
    assert survivor.get('activity_type') == 'camp'


def test_survivor_keeps_single_kid():
    rows = [
        _e('Lucie - Ramapo Camp starts', child='Lucie', sender=RAMAPO, desc='short'),
        _e('Lucie - Ramapo Camp starts', child='Lucie', sender=RAMAPO,
           desc='a much longer richer description with the bus and packing info'),
    ]
    survivor = select_survivor(group_events(rows)[0])
    assert survivor['child'] == 'Lucie'
    # richest (longest description) wins as the survivor base
    assert 'richer description' in survivor['description']


def test_two_kids_birthday_parties_same_invite_sender_stay_separate():
    # Allison Rothbart P0 (2026-06-06): two DIFFERENT kids' parties from the same
    # invitation sender extracted as "Celina's 4th Birthday Party" and "Charlie's
    # 4th Birthday Party". The generic words ("4th Birthday Party") gave a >=60%
    # title overlap, so they wrongly merged and Charlie's party disappeared. The
    # distinctive names (Celina vs Charlie) are DISJOINT -> never merge.
    pp = 'invites@paperlesspost.com'
    rows = [
        _e("Celina's 4th Birthday Party", child='Daniel', date='2026-06-12', sender=pp),
        _e("Charlie's 4th Birthday Party", child='Daniel', date='2026-06-12', sender=pp),
    ]
    assert len(group_events(rows)) == 2


def test_same_party_reminder_still_merges_after_guard():
    # The guard must NOT break the real same-event case: an invite + its reminder
    # for the SAME party share the distinctive name (Russell) -> still one group.
    pp = 'invites@paperlesspost.com'
    rows = [
        _e("Russell's 7th Birthday Party", date='2026-06-04', sender=pp,
           created='2026-06-04 04:15:59'),
        _e("Russell's 7th Birthday Party Reminder", date='2026-06-06', sender=pp,
           created='2026-06-04 15:59:06'),
    ]
    assert len(group_events(rows)) == 1


def test_different_senders_do_not_merge():
    rows = [
        _e('Ramapo Country Day Camp', sender=RAMAPO),
        _e('Ramapo Country Day Camp', sender='info@hampton.campminder.com'),
    ]
    assert len(group_events(rows)) == 2


def test_same_camp_domain_different_from_names_merge_to_family():
    # Real Ramapo bug (2026-06-05): TWO emails from office@ramapocamp.com with
    # DIFFERENT From names ("Ramapo Country Day Camp" vs "Ramapo Camp Office") for
    # the SAME camp + same first day. Camp identity keys on the DOMAIN, not the
    # display name, so they merge -> one Family row (both kids go to this camp).
    rows = [
        _e('Camp bus 13', child='Jack', date='2026-06-29',
           sender='Ramapo Country Day Camp <office@ramapocamp.com>',
           desc='Bus 13: pick-up 8:00 AM at 79th St.'),
        _e('Lucie -- Ramapo Camp starts', child='Lucie', date='2026-06-29',
           sender='Ramapo Camp Office <office@ramapocamp.com>',
           desc='Ramapo Country Day Camp summer session for Jack and Lucie.'),
    ]
    groups = group_events(rows)
    assert len(groups) == 1
    surv = select_survivor(groups[0])
    assert surv['child'] == 'Family'                       # both kids -> Family
    # the leftover single-kid title prefix is cleaned (pill says Family now)
    assert not surv['title'].lower().startswith('lucie')
    # the bus facet is folded into the survivor (exposed for the renderer)
    assert any('Bus 13' in l for l in (surv.get('_folded_lines') or []))
