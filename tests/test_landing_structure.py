"""Structural guard for the marketing templates.

2026-07-29: a scripted edit to the hero deleted the hero's closing
</section> through an off-by-one. Every section below the hero then
rendered INSIDE the hero's second grid column, so the desktop homepage
was a narrow right-hand strip for as long as it was live. Mobile looked
perfect, because .lp-hero collapses to one column under 900px, which is
why the mobile walkthrough that same day did not catch it.

Nothing in the test suite asserted the page's tags balance, so 7,455
passing tests said nothing was wrong. These do.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

_TEMPLATES = [
    'templates/_social_links.html',
    'templates/landing.html',
    'templates/for_parents.html',
    'templates/about.html',
    'templates/faq.html',
    'templates/login.html',
    'templates/pricing.html',
    'templates/family_calendar.html',
    'templates/skylight.html',
    'templates/kids_schedule.html',
    'templates/class_chat.html',
    'templates/home_v4.html',
    'templates/mothers_day_v2.html',
]

# Void elements never carry a closing tag.
_PAIRED = ('section', 'div', 'main', 'article', 'header', 'footer', 'nav')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _strip_noise(html):
    """Remove comments, script and style bodies so their contents can't be
    mistaken for markup."""
    html = re.sub(r'<!--.*?-->', '', html, flags=re.S)
    html = re.sub(r'\{#.*?#\}', '', html, flags=re.S)
    html = re.sub(r'<script\b.*?</script>', '', html, flags=re.S | re.I)
    html = re.sub(r'<style\b.*?</style>', '', html, flags=re.S | re.I)
    return html


@pytest.mark.parametrize('rel', _TEMPLATES)
@pytest.mark.parametrize('tag', _PAIRED)
def test_paired_tags_balance(rel, tag):
    html = _strip_noise(_read(rel))
    opens = len(re.findall(r'<%s\b' % tag, html, re.I))
    closes = len(re.findall(r'</%s>' % tag, html, re.I))
    assert opens == closes, (
        '%s: <%s> opened %d times, closed %d. An unclosed container nests '
        'everything after it inside the previous block, which is invisible '
        'on mobile and breaks the desktop layout.'
        % (rel, tag, opens, closes))


def test_landing_hero_closes_before_the_next_section():
    """The specific 2026-07-29 regression: the hero must close before any
    later section opens, or the rest of the page renders inside its grid."""
    html = _strip_noise(_read('templates/landing.html'))
    hero = html.index('<section class="lp-hero')
    after = html[hero + len('<section class="lp-hero'):]
    close = after.find('</section>')
    nxt = after.find('<section')
    assert close != -1, 'landing hero section is never closed'
    assert nxt == -1 or close < nxt, (
        'a new <section> opens before the hero closes, so every following '
        'section renders inside .lp-hero (display:grid, two columns)')


# ---- texting section: promoted + both directions shown (2026-07-31) -------

def _r2_html(app):
    from flask import render_template
    with app.test_request_context('/?r2=1'):
        return render_template('landing.html', preview_r2=True,
                               landing_v3=True, hero_variant='default',
                               signup_cta_url='/signup')


def test_texting_section_is_above_pricing(app):
    """Founder 2026-07-31: move it up. It was the last section before the
    footer, i.e. AFTER the buy decision, so the differentiator arrived too
    late to influence it."""
    html = _r2_html(app)
    i_text = html.find('The night before, we text you')
    i_price = html.find('<!-- PRICING -->')
    assert i_text > 0 and i_price > 0
    assert i_text < i_price, 'texting must come before the price'


def test_texting_section_shows_both_directions(app):
    """The heading leads with the night-before text. The section still
    sells both directions, so one mockup would prove only half of it."""
    html = _r2_html(app)
    assert '8:00 PM, the night before' in html      # we text her
    assert 'Any time, from anywhere' in html        # she texts us
    assert html.count('class="dnx-col"') == 2


def test_texting_mockup_reply_matches_what_we_actually_send(app):
    """A homepage must never show a reply the product doesn't produce.
    This is the real shape from sms_inbound._added_reply."""
    html = _r2_html(app)
    assert 'Got it. Added: Return Ethan&#39;s library books Fri Aug 7.' in html \
        or "Got it. Added: Return Ethan's library books Fri Aug 7." in html


def test_texting_copy_has_no_em_dashes(app):
    html = _r2_html(app)
    i = html.find('The night before, we text you')
    assert '—' not in html[i - 200:i + 900]


# ---- hero (works-with row removed 2026-08-01 at founder request) --------
# The row and its four tests are gone with the feature. Kicker + the
# once-only no-app claim are still worth pinning.

def test_hero_kicker_is_the_three_promises(app):
    html = _r2_html(app)
    assert 'No new app. No manual event entry. Never forward another ' \
           'email.' in html


def test_no_works_with_row_remains(app):
    """Deleted 2026-08-01. Nothing should reference it."""
    html = _r2_html(app)
    assert 'lp-works' not in html
    assert 'Works with Gmail' not in html


def test_no_app_claim_appears_once_not_twice(app):
    """The hero kicker carries the no-app promise; the texting section
    body dropped it 2026-07-31 so the same claim isn't made twice."""
    html = _r2_html(app)
    assert 'No app to download' not in html


def test_founder_section_order_2026_08_01(app):
    """The founder's explicit running order. Texting has moved three times
    in four days (below pricing 07-29, above pricing 07-31, after How It
    Works 08-01), so pin the WHOLE sequence rather than one pairwise
    relationship that the next move would silently satisfy."""
    html = _r2_html(app)
    order = [
        ('Hero', 'lp-hero-kicker'),
        ('Testimonial', 'Lauren, mom of 2'),
        ('How It Works', 'How it works'),
        ('Texting', 'The night before, we text you'),
        ('Security', 'CASA VERIFIED'),
        ('Share the load', 'Share the load'),
        ('Pricing', '<!-- PRICING -->'),
        ('Final CTA', 'lp-card-cta'),
    ]
    pos = [(name, html.find(m)) for name, m in order]
    for name, i in pos:
        assert i != -1, f'{name} missing from the homepage'
    assert [i for _, i in pos] == sorted(i for _, i in pos), \
        f'sections out of order: {pos}'


def test_how_it_works_figure_slot_is_present(app):
    """The scattered-inbox graphic. Hidden by onerror rather than removed
    if the file is absent, so a missing asset can never leave a broken
    image icon on the homepage."""
    html = _r2_html(app)
    assert 'lp-how-figure' in html
    assert 'how-it-works.png' in html
    assert 'onerror=' in html
    assert 'alt="On the left, a scatter of loose school notes' in html


def test_how_it_works_figure_serves_webp_with_png_fallback(app):
    """The source export was 3200px / 2.4 MB. The figure caps at 940px,
    so anything above 2x that is bytes the visitor pays for and never
    sees. WebP is 85 KB, the PNG fallback 422 KB."""
    html = _r2_html(app)
    assert '<picture>' in html
    assert 'how-it-works.webp' in html
    assert 'type="image/webp"' in html
    assert 'loading="lazy"' in html
    assert 'width="1880"' in html


def test_how_it_works_assets_exist_and_stay_small(app):
    """A homepage hero image is the easiest place to silently regress
    load time. Fail if either asset is missing or someone drops a raw
    export back in."""
    import os
    base = os.path.join(os.path.dirname(__file__), '..', 'static')
    webp = os.path.join(base, 'how-it-works.webp')
    png = os.path.join(base, 'how-it-works.png')
    assert os.path.exists(webp) and os.path.exists(png)
    assert os.path.getsize(webp) < 200 * 1024, 'webp over 200 KB'
    assert os.path.getsize(png) < 600 * 1024, 'png fallback over 600 KB'


# ---- pricing cadence toggle (restored 2026-08-01) ------------------------

def test_cadence_toggle_is_present_with_annual_preselected(app):
    """Founder restored the toggle 2026-08-01 (hidden 07-29). Annual stays
    the default so the cheaper price is what a cold visitor sees first."""
    html = _r2_html(app)
    assert 'lp-toggle-annual' in html and 'lp-toggle-monthly' in html
    assert 'id="lp-toggle-annual" class="active"' in html
    assert 'aria-label="Billing cadence"' in html


def test_pricing_card_opens_on_the_annual_price(app, monkeypatch):
    # The back-to-school promo is over (2026-10-07); the flag no longer
    # changes the page, in either state.
    for force in ('0', '1'):
        monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', force)
        html = _r2_html(app)
        assert 'id="lp-price-amount">$9.99<' in html
        assert 'Back to school pricing' not in html


def test_server_cadence_copy_matches_the_js_default(app, monkeypatch):
    """renderPrice() runs on load. If the server string differs, the copy
    visibly rewrites itself a beat after the page paints."""
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    html = _r2_html(app)
    cad = ('when billed annually ($119 a year). Save over 20% vs. '
           'paying monthly.')
    assert 'id="lp-price-cadence">%s<' % cad in html
    # priceFor() carries `was`/`save` fields (kept from the 2026-08-01 promo).
    assert ("return {amt: '$9.99', was: '', cad: '%s', save: ''};" % cad) in html
    assert "if (cadence === 'monthly') return {amt: '$12.99'" in html


def test_monthly_selection_reaches_every_cta_not_just_the_card(app):
    """THE MONEY BUG: showing $12.99 and charging $9.99. A visitor who picks
    Monthly at the pricing card and then clicks the HERO button must still
    land on the monthly plan."""
    html = _r2_html(app)
    assert "params.push('plan=monthly')" in html
    assert 'applyPlanParams(cardCta, cardCtaBase)' in html
    assert 'for (var k = 0; k < otherCtas.length; k++)' in html


def test_the_advertised_saving_is_arithmetically_true(app):
    """$9.99/mo annual = $119/yr; $12.99/mo = $155.88/yr; $36.88 saved =
    23.7%, so "over 20%" is true."""
    html = _r2_html(app)
    assert 'Save over 20%' in html
    assert 'Save 17%' not in html
    saved = (12.99 * 12 - 119) / (12.99 * 12) * 100
    assert 20 < saved < 25


def test_hero_eyebrow_carries_the_emotional_hook(app):
    """Founder 2026-08-01. The hook and the explanation kept fighting for
    the H1: a clever headline is unclear to cold traffic, a literal one
    carries no feeling. Splitting them across an eyebrow and an H1 lets
    each do one job. Eyebrow feels, H1 explains."""
    html = _r2_html(app)
    assert 'lp-hero-eyebrow' in html
    assert 'Stop being the only one who remembers' in html
    # It must sit ABOVE the headline, not after it.
    assert html.find('lp-hero-eyebrow') < html.find('<h1>')


def test_the_remembering_line_is_not_said_twice(app):
    """It moved from the Share the Load H2 up to the hero eyebrow. The
    page shouldn't make the same point in two places."""
    html = _r2_html(app)
    assert html.count('one who remembers') == 1
    # Share the Load now headlines with the pull-quote that used to sit
    # under it (founder 2026-08-01); the standalone line was deleted so
    # the page doesn't say it twice.
    assert 'An end to' in html
    assert html.count('I thought you had it') == 1


# ---- press placements after pricing (founder 2026-08-01) ------------------

def test_featured_in_credit_and_jordan_quote_render(app):
    html = _r2_html(app)
    assert 'As featured in' in html and 'The New York Post' in html
    assert 'It has already saved me from missing picture day' in html
    assert 'Jordan K.' in html
    assert 'Manhattan, three kids under 10, two schools' in html


def test_both_press_references_link_to_the_real_article(app):
    html = _r2_html(app)
    url = ('https://nypost.com/2026/05/15/lifestyle/'
          'working-mom-vibe-codes-app-with-claude-for-maycember-madness/')
    # Three: the red strip at the top (2026-10-07), the credit and the quote.
    assert html.count(url) == 3


def test_press_placements_sit_after_pricing_not_before(app):
    html = _r2_html(app)
    assert html.find('<!-- PRICING -->') < html.find('Jordan K.')
    assert html.find('One membership.') < html.find('As featured in')


def test_no_fabricated_avatar_photo_on_the_press_quote(app):
    """Becky's and Laura's testimonials never used a photo either. A
    stock/placeholder face on a real customer's real quote is exactly the
    kind of thing that reads as deceptive once noticed."""
    html = _r2_html(app)
    i = html.find('Jordan K.')
    nearby = html[max(0, i - 600):i + 200]
    assert '<img' not in nearby


def test_press_placements_excluded_from_mothers_day(app):
    html = app.test_client().get('/mothers-day').get_data(as_text=True)
    assert 'Jordan K.' not in html
    assert 'As featured in' not in html


# ---- NY Post strip at the very top (founder 2026-10-07, option A) ---------

def test_nypost_strip_sits_above_the_nav_with_their_masthead(app):
    html = app.test_client().get('/').get_data(as_text=True)
    strip = html.find('class="dn-nypost-strip"')
    assert strip != -1
    assert strip < html.find('class="lp-nav"')
    assert 'aria-label="New York Post"' in html      # their wordmark, not our font
    assert '#C60800' in html                           # their red
    assert 'As seen in' in html


def test_nypost_strip_not_on_mothers_day(app):
    html = app.test_client().get('/mothers-day').get_data(as_text=True)
    assert 'dn-nypost-strip' not in html
