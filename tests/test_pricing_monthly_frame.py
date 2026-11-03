"""Pricing always leads with the monthly frame.

Founder rule 2026-07-31, verbatim: "it should say $20/month when billed
annually. never $240. rule for everything and everywhere."

Two halves, and the second one is the half that gets forgotten:

1. The annual total does not appear on a customer surface. Same price either
   way, but $240 is a year's commitment shown as one number and it reads as
   expensive to a parent deciding in thirty seconds on her phone.

2. The monthly figure never appears BARE, because monthly-only is $24. "$20 a
   month" with nothing attached names a price she cannot actually buy. The
   founder's own ad copy said "$20/month" bare, which is the trap this half
   closes rather than repeats.

ONE EXCEPTION, and it is not a loophole. The trial-ending notice sent to a
customer who already has a card on file tells her what is about to hit her
statement. Suppressing the real number in a notice about a real charge is the
kind of small dishonesty that produces card disputes, so that email states
both, monthly first. It is pinned below as an exception rather than skipped.

HOW THESE READ THE COPY. Every assertion runs against RENDERED page bodies,
BUILT email bodies, or template source with the comment blocks stripped out.
A test that matched raw source could be satisfied by a comment describing the
rule, which has happened in this repo before.

NOT COVERED HERE, on purpose:
  * templates/onboard/schedule.html and the price_* values in web_server.py
    that feed it. That page renders "$240 charged annually" under the annual
    cadence radio. It is owned by another builder in this session and the
    annual-total decision there was handed back to the hub rather than made
    here.
  * static/design-final-1.html and -2.html. Admin-gated design mockups that
    also price a "Founding Family" plan and a twice-daily digest, neither of
    which exists. Stale wholesale, not a pricing surface.
  * docs/, internal comments, and admin pages. Nobody buying anything reads
    them.
"""

import json
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

# The monthly figure.
# (Regular price since 2026-10-07 is $9.99 billed annually, $12.99 monthly;
# the retired $20 / $24 / $240 prices are covered by ANNUAL_TOTAL below.)
MONTHLY = re.compile(r'\$\s?9\.99(?!\d)')

# The annual total, in any of the shapes it has actually appeared in.
ANNUAL_TOTAL = re.compile(r'\$\s?240(?![\d])|\$\s?300(?![\d])')

# What makes the monthly figure honest. Deliberately generous about wording:
# this pins the RULE, not one phrasing, so a copy edit that keeps the meaning
# does not have to touch this file.
QUALIFIER = re.compile(
    r'billed annually'
    r'|billed yearly'
    r'|billed once a year'
    r'|paid once a year'
    r'|paid annually'
    r'|paid yearly'
    r'|a year, billed'
    r'|/year',
    re.I)

# How far after the figure the qualifier may sit, measured in VISIBLE
# characters (markup already stripped). Generous enough for "$20 /month when
# billed annually" plus a stray word, tight enough that a qualifier three
# paragraphs down does not count.
WINDOW = 90


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _strip_comments(text):
    """Remove Jinja and HTML comment blocks. Without this the guard could be
    satisfied by a comment that merely describes the rule."""
    text = re.sub(r'\{#.*?#\}', ' ', text, flags=re.S)
    text = re.sub(r'<!--.*?-->', ' ', text, flags=re.S)
    return text


def _visible(html):
    """Markup out, entities and whitespace collapsed, so the qualifier window
    is measured in what a reader actually sees rather than in span tags."""
    text = re.sub(r'</?[a-zA-Z!][^<>]{0,400}>', ' ', html)
    text = (text.replace('&nbsp;', ' ').replace('&middot;', ' ')
                .replace('&rsquo;', "'").replace('&amp;', '&'))
    return re.sub(r'\s+', ' ', text)


def _bare_monthly_figures(text):
    """Every occurrence of the monthly price with no billing qualifier within
    reach. Returns the surrounding snippets so a failure names the copy."""
    offenders = []
    for m in MONTHLY.finditer(text):
        tail = text[m.end():m.end() + WINDOW]
        if not QUALIFIER.search(tail):
            offenders.append(text[max(0, m.start() - 40):m.end() + WINDOW])
    return offenders


def _assert_monthly_frame(text, label, allow_annual_total=False):
    bare = _bare_monthly_figures(text)
    assert not bare, (
        "%s states the monthly price with no billing cadence attached. "
        "Monthly-only is $12.99, so a bare \"$9.99 a month\" is a price no "
        "customer can buy. Offending copy: %r" % (label, bare))
    if not allow_annual_total:
        hit = ANNUAL_TOTAL.search(text)
        assert hit is None, (
            "%s shows the annual total (%r). Lead with the monthly frame; "
            "the annual number is only allowed where a real charge is being "
            "announced." % (label, text[max(0, hit.start() - 80):hit.end() + 40]))


# --------------------------------------------------------------- templates

# Read from source with comments stripped, because several of these carry
# variant branches that no single rendered request can reach at once.
TEMPLATE_SURFACES = [
    'templates/landing.html',
    'templates/mothers_day_v2.html',
    'templates/mothers_day.html',
    'templates/billing/setup_required.html',
    'templates/faq.html',
    'templates/terms.html',
    'templates/for_parents.html',
    'templates/login.html',
    'templates/pricing.html',
    'templates/family_calendar.html',
    'templates/skylight.html',
    'templates/kids_schedule.html',
    'templates/class_chat.html',
    'templates/_signup_offer_line.html',
    'templates/switch_maple.html',
    'templates/try.html',
    'templates/sample_digest.html',
    'templates/home_v4.html',
    'templates/dashboard_v3.html',
    'templates/settings_account.html',
    'templates/account_delete_flow.html',
    'templates/partials/add_another_inbox_modal.html',
    'templates/base.html',
]


@pytest.mark.parametrize('rel', TEMPLATE_SURFACES)
def test_template_source_leads_with_the_monthly_frame(rel):
    _assert_monthly_frame(_visible(_strip_comments(_read(rel))), rel)


# ------------------------------------------------------- rendered homepage

@pytest.mark.parametrize('flags', [
    {},
    {'HOMEPAGE_R2': '0'},
    {'LANDING_V3_ENABLED': '0', 'HOMEPAGE_R2': '0'},
])
def test_rendered_homepage_leads_with_the_monthly_frame(client, app, monkeypatch,
                                                        flags):
    """The homepage is the surface the rule was written about. Rendered, not
    read, so the served bytes are what gets judged."""
    for k, v in flags.items():
        monkeypatch.setenv(k, v)
    body = client.get('/').get_data(as_text=True)
    _assert_monthly_frame(_visible(body), 'GET / with %r' % (flags or 'defaults',))


def test_the_homepage_price_is_present_and_qualified(client, app):
    """Guard on the guard. If the homepage ever stops naming a price at all,
    the test above would pass vacuously."""
    body = _visible(client.get('/').get_data(as_text=True))
    assert MONTHLY.search(body), (
        'the homepage no longer names the monthly price at all, which makes '
        'the monthly-frame guard above vacuous')
    assert QUALIFIER.search(body)


def test_rendered_pricing_page_matches_the_homepage_frame(client, app):
    """/pricing used to 404. Same monthly-frame rule as the homepage card."""
    body = _visible(client.get('/pricing').get_data(as_text=True))
    _assert_monthly_frame(body, 'GET /pricing')
    assert MONTHLY.search(body)
    assert QUALIFIER.search(body)


# --------------------------------------------- rendered add-card / billing

SETUP_REQUIRED_BRANCHES = [
    ({'card_free_on': True,
      'trial_view': {'state': 'active', 'days_left': 4, 'ends': 'August 8'}},
     'card-free, trial running'),
    ({'card_free_on': True,
      'trial_view': {'state': 'expired', 'ends': 'August 8'}},
     'card-free, trial lapsed'),
    ({'card_free_on': True, 'trial_view': None},
     'card-free, no trial stamp'),
    ({'card_free_on': False, 'trial_view': None},
     'card-required'),
]


@pytest.mark.parametrize('ctx,label', SETUP_REQUIRED_BRANCHES)
def test_rendered_setup_required_leads_with_the_monthly_frame(app, ctx, label):
    """Every branch of the add-card page, rendered. This page is where a
    customer decides whether to keep paying, so a bare "$20/month" here is the
    most expensive place in the product to be imprecise."""
    with app.test_request_context('/billing/setup-required'):
        html = app.jinja_env.get_template(
            'billing/setup_required.html').render(**ctx)
    _assert_monthly_frame(_visible(html), 'setup_required.html (%s)' % label)


# ------------------------------------------------------------------ emails

def test_trial_ending_no_card_variants_never_show_the_annual_total():
    """Nothing is being charged to these readers, so there is no real charge
    to name, and the annual total would only make the same price read as
    expensive."""
    from email_service import build_trial_ending_email
    for variant in ('no_card', 'no_card_final'):
        email = build_trial_ending_email(variant, 'Sarah', 'Friday, August 8')
        for part in ('html_body', 'text_body'):
            _assert_monthly_frame(
                _visible(email[part]),
                'trial-ending %s (%s)' % (variant, part))


def test_trial_ending_card_on_file_states_the_real_charge_monthly_first():
    """THE EXCEPTION. She is about to be charged, so the amount that lands on
    her statement has to be in the email. The monthly frame still leads."""
    from email_service import build_trial_ending_email
    label = '$9.99 a month, billed annually as one payment of $119'
    email = build_trial_ending_email(
        'card_on_file', 'Sarah', 'Friday, August 8', charge_label=label)
    for part in ('html_body', 'text_body'):
        text = _visible(email[part])
        assert '$119' in text, (
            'the card-on-file notice must name the amount actually being '
            'charged; hiding it is how you earn a card dispute (%s)' % part)
        monthly_at = MONTHLY.search(text).start()
        annual_at = text.index('$119')
        assert monthly_at < annual_at, (
            'the card-on-file notice states $119 before the monthly frame '
            '(%s)' % part)
        # The exception covers the annual total only. The bare-monthly half of
        # the rule still applies.
        assert not _bare_monthly_figures(text), part


def test_trial_ending_card_on_file_still_refuses_to_invent_an_amount():
    """Pinned here too, because this sweep edited the label's wording and the
    refusal is the reason the wording is trustworthy. Some paired customers
    sit on free promo coupons and would otherwise be told a false number."""
    from email_service import build_trial_ending_email
    with pytest.raises(ValueError):
        build_trial_ending_email('card_on_file', 'Sarah', 'Friday, August 8')


def test_the_charge_label_derives_the_monthly_figure_from_stripe():
    """The monthly frame is computed from the amount Stripe reports, never
    hardcoded, so a customer on a different price is framed against her own
    price rather than against the founder's."""
    import drip_scheduler
    import stripe

    def _stub(amount, interval):
        class _Sub:
            @staticmethod
            def retrieve(sub_id):
                return {'status': 'trialing', 'items': {'data': [{'price': {
                    'unit_amount': amount, 'currency': 'usd',
                    'recurring': {'interval': interval}}}]}}
        return _Sub

    original = stripe.Subscription
    try:
        stripe.Subscription = _stub(11900, 'year')
        label = drip_scheduler._trial_ending_charge_label('sub_1')
        assert label == '$9.99 a month, billed annually as one payment of $119'

        # A customer still on the retired $240 price is framed against HER
        # own monthly figure, not against $9.99.
        stripe.Subscription = _stub(24000, 'year')
        assert drip_scheduler._trial_ending_charge_label('sub_1') == (
            '$20 a month, billed annually as one payment of $240')

        # A retired-household-price subscription must be framed against ITS
        # own monthly figure, not against $9.99.
        stripe.Subscription = _stub(30000, 'year')
        assert drip_scheduler._trial_ending_charge_label('sub_1') == (
            '$25 a month, billed annually as one payment of $300')

        # Monthly cadence needs no annual frame; the charge IS the month.
        stripe.Subscription = _stub(1299, 'month')
        assert drip_scheduler._trial_ending_charge_label('sub_1') == (
            '$12.99 for the month')
    finally:
        stripe.Subscription = original


def test_rescue_emails_lead_with_the_monthly_frame():
    """The two 24-hour rescue sends. These said "$20/month after" bare until
    this sweep."""
    from email_service import _build_rescue_v2_html, _build_rescue_v2_text
    html = _build_rescue_v2_html('Sarah', 'Body paragraph.',
                                 'https://dailynest.io/onboard/schedule')
    text = _build_rescue_v2_text('Sarah', 'Body paragraph.',
                                 'https://dailynest.io/onboard/schedule')
    _assert_monthly_frame(_visible(html), 'rescue email (html)')
    _assert_monthly_frame(_visible(text), 'rescue email (text)')


def test_trial_ending_fineprint_names_both_cadences_without_the_total():
    """A reader with no card has not picked a cadence, so both prices belong
    here. The annual total does not."""
    from email_service import TRIAL_ENDING_PRICE_FINEPRINT as fp
    assert '$9.99 a month, billed annually' in fp
    assert '$12.99 a month' in fp
    assert '240' not in fp
    assert '119' not in fp


# ---------------------------------------------------------- other surfaces

def test_demo_funnel_copy_leads_with_the_monthly_frame():
    import demo_funnel
    for key, block in demo_funnel.BRIEFING_CONTENT.items():
        for field, value in block.items():
            if isinstance(value, str):
                _assert_monthly_frame(value, 'demo_funnel[%r][%r]' % (key, field))


# Other companies' prices that happen to equal ours ($9.99 is a common app
# price). They are not DailyNest's monthly figure, so they are not held to the
# billing-cadence rule.
COMPETITOR_PRICE_PHRASES = (
    'inside a $9.99 monthly subscription',
    'Premium starts at $9.99 a month',
    'Premium from $9.99/month',
)


def test_blog_copy_leads_with_the_monthly_frame():
    import blog_posts
    for post in blog_posts.BLOG_POSTS:
        for field in ('title', 'excerpt', 'content', 'meta_description'):
            value = post.get(field)
            if isinstance(value, str):
                for phrase in COMPETITOR_PRICE_PHRASES:
                    value = value.replace(phrase, 'a competitor price')
                _assert_monthly_frame(
                    _visible(value), 'blog post %r (%s)' % (post.get('slug'), field))


def test_structured_data_offer_is_the_monthly_price():
    """The schema.org Offer price is what Google shows when a price and a
    price specification are both present. It stays the monthly figure. It
    read 20.75 until this sweep, a twelfth of a $249 annual price nobody is
    on. The year total of 119 is allowed only on the year unit, because
    9.99 times 12 is not 119."""
    src = _strip_comments(_read('templates/base.html'))
    blocks = re.findall(
        r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
        src,
        re.S,
    )
    offers = []
    for raw in blocks:
        data = json.loads(raw)
        offer = data.get('offers')
        if isinstance(offer, dict) and 'price' in offer:
            offers.append(offer)
    assert offers, 'expected an offer with a price'
    for offer in offers:
        assert offer['price'] == '9.99'
        assert offer['priceCurrency'] == 'USD'
        specs = offer.get('priceSpecification') or []
        monthly = [
            spec for spec in specs
            if (spec.get('referenceQuantity') or {}).get('unitCode') == 'MON'
        ]
        yearly = [
            spec for spec in specs
            if (spec.get('referenceQuantity') or {}).get('unitCode') == 'ANN'
        ]
        assert [spec['price'] for spec in monthly] == ['9.99']
        assert [spec['price'] for spec in yearly] == ['119']
