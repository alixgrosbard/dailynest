"""Founder-directed digest cleanup (2026-07-28): strip copy that teaches
controls the fleet-wide new layout no longer renders, strip the "we'll learn
from it" language, de-duplicate the footer settings link, and enforce the
ONE-ASK rule (a single digest renders at most one onboarding callout).

Backstory: a brand-new customer's first digest showed ZERO content items then
THREE stacked onboarding cards, and every control those cards named (Edit,
Dismiss, Who's got it?) had already been cut from the new-layout rows — the
copy taught three buttons that no longer exist. These tests lock the fix so it
can't silently regress.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('SECRET_KEY', 'test')

from digest_sender import DigestSender


# ---------------------------------------------------------------------------
# A DB stub that makes BOTH the add-your-kids AND the share-the-load callouts
# eligible at once (brand-new account: no kids, no co-parent recipient, created
# just now). Before the ONE-ASK chooser, a household like this stacked several
# cards. `get_*` returns [] like the render harness; get_user returns a fresh
# account so the age-gated share-load callout also qualifies.
# ---------------------------------------------------------------------------
class _BrandNewStubDB:
    def __init__(self):
        self._created = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')

    def get_user(self, *a, **k):
        return {'created_at': self._created}

    def get_user_children(self, *a, **k):
        return []

    def get_digest_parents(self, *a, **k):
        return []

    def get_affordance_click_counts(self, *a, **k):
        return {}

    def __getattr__(self, name):
        if name.startswith('get_'):
            return lambda *a, **k: []
        return lambda *a, **k: None


def _sender(variant='new', db=None):
    s = DigestSender(None, 'https://dailynest.io',
                     db if db is not None else _BrandNewStubDB(),
                     user_id='u-test')
    s._render_variant = variant
    return s


def _empty_shape():
    return {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}


def _full_html(variant='new', db=None):
    return _sender(variant, db)._generate_html_v2(_empty_shape(), 0)


# ---------------------------------------------------------------------------
# ONE-ASK RULE — at most one onboarding callout per digest, even when several
# are eligible. The brand-new account below qualifies for BOTH add-kids and
# share-the-load; exactly one card (the higher-priority add-kids) must render.
# ---------------------------------------------------------------------------
class TestOneAskRule:
    def test_both_callouts_eligible_but_only_one_renders(self):
        db = _BrandNewStubDB()
        s = _sender('new', db)
        # Sanity: in isolation, BOTH callouts are individually eligible.
        assert 'Add your kids' in s._v2_render_add_kids_top_callout()
        assert 'Share the load' in s._v2_render_share_load_top_callout()

        html = _full_html('new', db)
        # The assembled digest picks exactly one — add-kids wins on priority.
        assert 'Add your kids' in html
        assert 'Share the load' not in html

    def test_add_kids_is_the_single_highest_priority_card(self):
        # Two eligible callouts -> the digest renders add-kids, not share-load.
        # The add-kids CARD renders exactly once (one settings/children CTA);
        # share-load's card + its recipients CTA are absent entirely.
        html = _full_html('new')
        assert html.count('/settings/children') == 1
        assert 'Share the load' not in html
        assert '/settings/recipients' not in html

    def test_share_load_wins_when_add_kids_not_eligible(self):
        # A household WITH a kid drops add-kids; share-load is then the single
        # eligible card and must render (proves the chooser isn't hard-wired to
        # add-kids, it falls through the priority tuple).
        class _HasKidStubDB(_BrandNewStubDB):
            def get_user_children(self, *a, **k):
                return [{'name': 'Nolan'}]
        db = _HasKidStubDB()
        s = _sender('new', db)
        assert s._v2_render_add_kids_top_callout() == ''
        html = _full_html('new', db)
        assert 'Share the load' in html
        assert 'Add your kids' not in html


# ---------------------------------------------------------------------------
# STALE-CONTROL GUARD — the new-layout digest must never name a PER-ROW control
# its rows don't render. This is the founder-facing regression that started the
# whole cleanup: rows dropped Edit / Dismiss / "Who's got it?" but the copy
# still taught them. (The add-kids nudge card carries its own working "Dismiss"
# link that dismisses the CARD — that's a live affordance, not a stale row
# control, so these guards run on a household WITH a kid where the nudge card
# doesn't render and the only Edit/Dismiss/Who's-got-it that could appear would
# be a per-row one.)
# ---------------------------------------------------------------------------
class _KidContentDB(_BrandNewStubDB):
    def get_user_children(self, *a, **k):
        return [{'name': 'Jack'}]


def _kid_content_shape():
    return {
        'events': [{'title': 'Field Day', 'date':
                    (datetime.now() + timedelta(days=2)).strftime('%Y-%m-%d 09:00'),
                    'child': 'Jack', 'id': 'ev-1', 'gmail_id': 'g1'}],
        'action_items': [{'task': 'Sign the field-trip form',
                          'deadline': (datetime.now() + timedelta(days=3)).strftime('%Y-%m-%d'),
                          'child': 'Jack', '_action_id': 'a1', 'gmail_id': 'g2'}],
        'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}


class TestNewVariantNamesNoDeletedControls:
    def test_no_deleted_row_controls_quiet_digest(self):
        # Quiet, kid registered -> no nudge card -> no legitimate Dismiss link.
        html = _sender('new', _KidContentDB())._generate_html_v2(
            {'events': [], 'action_items': [], 'items_to_bring': [],
             'schedule_changes': [], 'coming_up': []}, 0)
        assert "Who's got it" not in html
        assert "Who’s got it" not in html  # curly apostrophe variant
        assert '>Edit<' not in html
        assert '>Dismiss<' not in html

    def test_no_deleted_row_controls_with_content(self):
        # Populated digest: real event + to-do rows. The new-layout rows render
        # only + Calendar / Hide / See email — never Edit / Dismiss / Who's-got-it.
        html = _sender('new', _KidContentDB())._generate_html_v2(_kid_content_shape(), 5)
        assert "Who's got it" not in html
        assert "Who’s got it" not in html
        assert '>Edit<' not in html
        assert '>Dismiss<' not in html


# ---------------------------------------------------------------------------
# "WE'LL LEARN FROM IT" — stripped from every rendered variant.
# ---------------------------------------------------------------------------
class TestLearnFromItStripped:
    def test_new_variant_footer_has_no_learn_from_it(self):
        html = _full_html('new')
        assert 'learn from it' not in html
        assert 'learn and improve' not in html
        # The Hide + reply instruction survives and stands on its own.
        assert "Hide anything that isn't yours" in html

    def test_old_variant_footer_has_no_learn_from_it(self):
        html = _full_html('old')
        assert 'learn from it' not in html
        assert 'learn and improve' not in html


# ---------------------------------------------------------------------------
# FOOTER SETTINGS LINK — exactly one, not two.
# ---------------------------------------------------------------------------
class TestFooterSettingsDeDuped:
    def test_single_settings_link_new_variant_quiet(self):
        html = _full_html('new')
        # Only the "Open Dashboard · Digest Settings" row links to /settings.
        assert html.count('>Digest Settings<') == 1
        assert '>Digest settings<' not in html  # standalone sign-off link gone

    def test_single_settings_link_new_variant_with_content(self):
        # Non-quiet digest: the sign-off sentence renders, but still no second
        # settings link trailing it.
        class _KidContentDB(_BrandNewStubDB):
            def get_user_children(self, *a, **k):
                return [{'name': 'Jack'}]
        db = _KidContentDB()
        shape = {
            'events': [{'title': 'Field Day', 'date':
                        (datetime.now() + timedelta(days=2)).strftime('%Y-%m-%d 09:00'),
                        'child': 'Jack', 'id': 'ev-1', 'gmail_id': 'g1'}],
            'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
        html = _sender('new', db)._generate_html_v2(shape, 3)
        assert html.count('>Digest Settings<') == 1
        assert '>Digest settings<' not in html
