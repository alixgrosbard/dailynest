"""Founder-directed digest cleanup (2026-07-28): ZERO growth/education cards in
the digest, strip copy that teaches controls the new layout no longer renders,
strip the "we'll learn from it" language, and de-duplicate the footer settings
link.

Backstory: a brand-new customer's first digest showed ZERO content items then
THREE stacked onboarding cards, and every control those cards named (Edit,
Dismiss, Who's got it?) had already been cut from the new-layout rows — the
copy taught three buttons that no longer exist. The founder's rule: the digest
is the product and its job is proof; growth asks belong in the drip sequence,
not inside the digest. So every promo/education callout was deleted. The only
survivor is a single diagnostic SENTENCE (no card, no CTA) that explains why a
digest is light when no kids are registered. These tests lock that.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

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
# ZERO-PROMO-CARD RULE — the digest renders no growth/education callout, even
# for the brand-new account below that used to qualify for all of them at once.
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

    def test_diagnostic_sentence_present_and_is_plain_body_copy(self):
        """The one permitted survivor states WHY the digest is light (no kids
        registered, empty digest). It renders as body copy \u2014 no pill CTA, no
        settings/dismiss link \u2014 and the digest carries no CTA pill at all on
        this empty shape."""
        db = _BrandNewStubDB()
        html = _full_html('new', db)
        assert 'no kids are set up yet' in html
        # A sentence, not a card: no pill button, no CTA links.
        assert 'border-radius:100px' not in html   # pill-button radius
        assert 'Add your kids \u2192' not in html
        assert '/settings/children' not in html
        assert '/digest/nudge/kids/dismiss' not in html
        # And not wrapped in a bordered card: the diagnostic sentence renders
        # as a bare <p>, so the markup immediately around it carries no card
        # border / border-radius styling.
        _i = html.index('no kids are set up yet')
        _around = html[max(0, _i - 400):_i + 200]
        assert 'border:' not in _around
        assert 'border-radius' not in _around
        assert '<p ' in _around  # it's a paragraph, not a <div> card

    def test_no_diagnostic_sentence_when_kids_registered(self):
        class _HasKidStubDB(_BrandNewStubDB):
            def get_user_children(self, *a, **k):
                return [{'name': 'Nolan'}]
        html = _full_html('new', _HasKidStubDB())
        assert 'no kids are set up yet' not in html


# ---------------------------------------------------------------------------
# STALE-CONTROL GUARD — the new-layout digest must never name a PER-ROW control
# its rows don't render. This is the founder-facing regression that started the
# whole cleanup: rows dropped Edit / Dismiss / "Who's got it?" but the copy
# still taught them.
#
# Scope, precisely (a folded row DOES still leak, so don't over-claim):
#   - "Who's got it?" is genuinely gone in the new variant — the row rebuilds
#     affordances_html and never reaches the old assignment block.
#   - The PARENT row's Edit / Dismiss are gone — the new variant rebuilds its
#     affordance line as + Calendar / Hide / See email.
#   - But a FOLDED sub-line still renders Edit · Dismiss: _v2_subline_affordances
#     (digest_sender.py:10212) has NO _is_new_variant() gate and fires whenever
#     _fix_it_enabled is true (every user). _v2_sublines_html (:10742) is called
#     unconditionally for any non-compressed row. So the fold path leaks the
#     deleted vocabulary in production today. The behaviour fix is held for
#     founder greenlight (task #264, lands with the drip rewrite); the xfail
#     below covers the fold path so it flips green the moment #264 ships.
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


def _folded_kid_content_shape():
    """A dated to-do that carries FOLDED sub-lines. This is the path the plain
    _kid_content_shape() never exercised. The sub-line member dict MUST sit
    under the 'action' key — _v2_sublines_html reads s.get('action'), so a
    subline shaped {'text':..., '_action_id':...} renders no links and would
    make the guard falsely pass."""
    return {
        'events': [], 'items_to_bring': [], 'schedule_changes': [], 'coming_up': [],
        'action_items': [{
            'task': 'Sign the field-trip form',
            'deadline': (datetime.now() + timedelta(days=3)).strftime('%Y-%m-%d'),
            'child': 'Jack', '_action_id': 'a1', 'gmail_id': 'g2',
            '_sublines': [
                {'text': 'Return the signed slip to the front office',
                 'action': {'_action_id': 'a2'}},
                {'text': 'Pay the $12 bus fee',
                 'action': {'_action_id': 'a3'}},
            ],
        }],
    }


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
        # Populated digest, PARENT rows only (no fold). The new-layout parent
        # row renders + Calendar / Hide / See email — never Edit / Dismiss.
        html = _sender('new', _KidContentDB())._generate_html_v2(_kid_content_shape(), 5)
        assert "Who's got it" not in html
        assert "Who’s got it" not in html
        assert '>Edit<' not in html
        assert '>Dismiss<' not in html

    def test_whos_got_it_gone_even_on_folded_rows(self):
        # "Who's got it?" is genuinely gone in the new variant regardless of
        # folding — the assignment block is never reached. (Edit/Dismiss on the
        # fold is a separate, still-open leak; see the xfail below.)
        html = _sender('new', _KidContentDB())._generate_html_v2(
            _folded_kid_content_shape(), 5)
        assert "Who's got it" not in html
        assert "Who’s got it" not in html

    @pytest.mark.xfail(strict=True, reason=(
        "Known leak, held for founder greenlight (task #264): folded sub-lines "
        "still render Edit · Dismiss in the new variant because "
        "_v2_subline_affordances has no _is_new_variant() gate. This test flips "
        "to a real pass the moment the behaviour fix lands; strict=True forces a "
        "failure (xpass) if someone fixes it without removing this marker."))
    def test_folded_row_leaks_deleted_controls_until_264(self):
        html = _sender('new', _KidContentDB())._generate_html_v2(
            _folded_kid_content_shape(), 5)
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
