"""Membership-org content filter (2026-06-07). These are affiliation orgs the
family has a real relationship with (JCC, synagogue, school education foundation,
Girl Scouts) that mix GENERAL org marketing (galas, council news, fundraisers,
public celebrations) with REAL child logistics (troop meetings, enrolled
camp/class sessions, ceremonies). Sender-blocking is unsafe — it eats the real
kid mail. So we judge PER EVENT: keep anything with a child-specific hook, flag
only the general org content. Born SHADOW-ONLY after the 2026-06-07
semantic-reconcile incident that dropped real kid events from a digest.

The load-bearing bias: KEEP generously. A wrongly-dropped enrolled-kid row is far
worse than a little org-news slipping through.
"""
import membership_org_filter as mof


def _ev(title, sender='', activity_type='', **kw):
    d = {'title': title, 'source_sender': sender, 'activity_type': activity_type}
    d.update(kw)
    return d


# ---------- sender recognition ----------

def test_recognizes_curated_membership_orgs():
    for s in ('info@jccmw.org', 'crs@crsnyc.org',
              'info@piedmonteducationfoundation.ccsend.com',
              'gsnorcal@email.girlscouts.org'):
        assert mof.is_membership_org_sender(s), s


def test_non_member_sender_is_not_one():
    assert not mof.is_membership_org_sender('teacher@ps321.org')
    assert not mof.is_membership_org_sender('hi@gardenblast.org')
    assert not mof.is_membership_org_sender('')


# ---------- child-specific hook (the keep test) ----------

def test_general_org_content_has_no_hook():
    for t in ('Council News: June 2026',
              'Spring Fling 2026 Gala: A Night Licensed to Give',
              'Celebrate Teacher Appreciation Week: Donate to the Gift Fund',
              'Judaism 101 with Rabbi Goldberg',
              'LGBTQ+ Pride Month'):
        assert not mof.has_child_specific_hook(_ev(t)), t


def test_enrolled_logistics_keep():
    for t in ('Troop 60412 Bridging Ceremony',
              'Hebrew School pickup at 5:00pm',
              'Summer Camp registration opens Monday',
              'Daisy meeting Tuesday', 'Badge workshop for cadettes'):
        assert mof.has_child_specific_hook(_ev(t)), t


def test_age_or_grade_band_keeps():
    assert mof.has_child_specific_hook(_ev('Youth Group Shul-In (5th & 6th Grade)'))
    assert mof.has_child_specific_hook(_ev('Art class Ages 6-9'))


def test_named_kid_in_content_keeps():
    assert mof.has_child_specific_hook(_ev("Ava's bridging ceremony"), kid_names=('Ava',))
    # the same title without that kid registered -> no hook
    assert not mof.has_child_specific_hook(_ev('Quarterly donor reception'), kid_names=('Ava',))


def test_kid_activity_type_keeps():
    assert mof.has_child_specific_hook(_ev('Shabbat dinner', activity_type='religious'))
    assert mof.has_child_specific_hook(_ev('Recital', activity_type='arts'))


# ---------- evaluate(): only judges membership-org senders ----------

def test_evaluate_flags_only_general_member_org_items():
    items = [
        _ev('Council News: June 2026', 'gsnorcal@email.girlscouts.org'),       # drop
        _ev('Troop 123 meeting', 'gsnorcal@email.girlscouts.org'),             # keep (hook)
        _ev('Spring Concert', 'office@ps321.org'),                             # keep (not member-org)
        _ev('Gala fundraiser', 'info@jccmw.org'),                              # drop
    ]
    kept, would_drop = mof.evaluate(items, kid_names=())
    dropped = {i['title'] for i in would_drop}
    assert dropped == {'Council News: June 2026', 'Gala fundraiser'}
    assert {'Troop 123 meeting', 'Spring Concert'} <= {i['title'] for i in kept}


def test_non_member_org_items_are_never_judged():
    # A general-sounding title from a NON member-org sender is left alone.
    kept, would_drop = mof.evaluate([_ev('Newsletter roundup', 'hi@randomschool.org')], ())
    assert would_drop == []


# ---------- gating: shadow-by-default, enforce only on env+allowlist ----------

def test_live_enabled_defaults_off(monkeypatch):
    monkeypatch.delenv('MEMBERSHIP_ORG_FILTER_ENABLED', raising=False)
    assert mof.live_enabled('alixgrosbard@gmail.com') is False


def test_live_enabled_is_env_master_switch_for_all_users(monkeypatch):
    # Ramped to all users 2026-06-07 — env flag is the master switch, no allowlist.
    monkeypatch.setenv('MEMBERSHIP_ORG_FILTER_ENABLED', '1')
    assert mof.live_enabled('alixgrosbard@gmail.com') is True
    assert mof.live_enabled('any-customer@example.com') is True
    monkeypatch.setenv('MEMBERSHIP_ORG_FILTER_ENABLED', '0')
    assert mof.live_enabled('any-customer@example.com') is False


def test_shadow_runs_for_all_users():
    # The pass runs for everyone (drops nothing unless live_enabled).
    assert mof.shadow_enabled('alixgrosbard@gmail.com') is True
    assert mof.shadow_enabled('any-customer@example.com') is True


# ---------- review hardening: B4 kid-attribution keep-fence ----------

def test_attribution_alone_does_not_keep_general_org_content():
    # CRS/JCC mis-route a whole feed to ONE enrolled kid (every CRS email -> 'Cody').
    # So the row's child_name is NOT a trustworthy keep signal for these senders —
    # a general adult row attributed to a registered kid is still judged by content.
    item = _ev('Daytime Mah Jongg', 'crs@crsnyc.org', child='Cody')
    assert not mof.has_child_specific_hook(item, kid_names=('Cody',))
    item2 = _ev('Judaism 101 with Rabbi Goldberg', 'crs@crsnyc.org', child='Cody')
    assert not mof.has_child_specific_hook(item2, kid_names=('Cody',))


def test_kid_named_in_the_title_is_kept():
    # The kid named IN THE CONTENT is the reliable signal -> keep.
    item = _ev('Cody update from the troop', 'crs@crsnyc.org', child='Family')
    assert mof.has_child_specific_hook(item, kid_names=('Cody',))


# ---------- review hardening: A4 bare-title kid-ceremony recall ----------

def test_real_member_org_kid_ceremonies_are_kept():
    # These are real enrolled-kid events these exact senders send. None may be
    # flagged would_drop (no spelled-out-grade / religious / scouting recall gap).
    for t in ('Investiture', 'Court of Honor', 'Tot Shabbat', 'Mitzvah Day',
              'Eighth Grade Promotion', 'Religious School begins',
              'Welcome back to Hebrew School', 'World Thinking Day',
              'Color War', 'Purim Carnival', 'Consecration', 'Bridging'):
        assert mof.has_child_specific_hook(_ev(t)), t


# ---------- review: action-shape items flow through evaluate ----------

def test_action_shape_items_are_judged_by_task_and_item_keys():
    # action_items carry 'task'; items_to_bring carry 'item' (not 'title').
    keep, drop = mof.evaluate([
        {'task': 'Register Ava for day camp', 'source_sender': 'info@jccmw.org'},
        {'item': 'Gala silent-auction donation', 'source_sender': 'info@jccmw.org'},
    ], kid_names=('Ava',))
    assert [d.get('item') for d in drop] == ['Gala silent-auction donation']
    assert any(k.get('task', '').startswith('Register') for k in keep)
