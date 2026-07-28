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
class TestNoPromoCards:
    """Founder decision 2026-07-28: the digest carries ZERO growth/education
    cards. The digest is the product and its only job is proof; a growth ask
    inside it weakens that proof, and on a free-trial user's FIRST digest it
    turns "look what we found for you" into "here is your homework." Education
    and growth asks live in the drip sequence. The only survivor is a single
    diagnostic SENTENCE (no card, no CTA button) explaining why a digest is
    light when no kids are registered."""

    def test_brand_new_household_gets_no_promo_cards(self):
        db = _BrandNewStubDB()
        html = _full_html('new', db)
        # Every former card is gone, even though this household is the exact
        # profile that used to qualify for all of them at once.
        assert 'Share the load' not in html
        assert 'Add your kids' not in html
        assert 'Add a recipient' not in html
        assert '/settings/recipients' not in html

    def test_household_with_kid_also_gets_no_promo_cards(self):
        class _HasKidStubDB(_BrandNewStubDB):
            def get_user_children(self, *a, **k):
                return [{'name': 'Nolan'}]
        html = _full_html('new', _HasKidStubDB())
        assert 'Share the load' not in html
        assert 'Add a recipient' not in html

    def test_diagnostic_sentence_has_no_card_or_pill_button(self):
        """The one permitted survivor states WHY the digest is light. It must
        read as body copy: no bordered card, no pill CTA."""
        db = _BrandNewStubDB()
        html = _full_html('new', db)
        if 'no kids are set up yet' in html:
            # It is a sentence, not a card: no pill button, no card border.
            assert 'border-radius:100px' not in html
            assert 'Add your kids \u2192' not in html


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
