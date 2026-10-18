"""Public-page search fixes: redirects, llms.txt, and JSON-LD that parses."""

import json
import re

from blog_posts import SLUG_REDIRECTS, get_post_by_slug
from blog_publisher import _slugify

_LDJSON = re.compile(
    r'<script type="application/ld\+json">\s*(.*?)\s*</script>',
    re.DOTALL,
)

_FULL_ALREADY = (
    'you-dont-need-another-app-you-need-the-three-things-you-already-have-to-actually-work'
)
_FULL_REVIEWED = (
    'best-back-to-school-apps-for-parents-in-2026-reviewed-honestly-including-ours'
)


def _blocks(html):
    return _LDJSON.findall(html)


def _parsed(html):
    blocks = _blocks(html)
    assert blocks, 'page has no JSON-LD'
    parsed = []
    for raw in blocks:
        assert '&#39;' not in raw
        parsed.append(json.loads(raw))
    return parsed


def test_truncated_blog_slugs_redirect(client):
    for old, new in SLUG_REDIRECTS.items():
        resp = client.get('/blog/' + old)
        assert resp.status_code == 301
        assert resp.headers['Location'].endswith('/blog/' + new)
        live = client.get('/blog/' + new)
        assert live.status_code == 200


def test_full_slugs_are_the_untruncated_titles():
    already = get_post_by_slug(_FULL_ALREADY)
    reviewed = get_post_by_slug(_FULL_REVIEWED)
    assert already is not None and reviewed is not None
    assert _slugify(already['title']) == _FULL_ALREADY
    assert _slugify(reviewed['title']) == _FULL_REVIEWED
    assert _FULL_ALREADY not in SLUG_REDIRECTS
    assert get_post_by_slug(
        'you-dont-need-another-app-you-need-the-three-things-you-already-have-t'
    ) is None


def test_school_email_count_post_uses_the_git_date():
    post = get_post_by_slug('too-many-school-emails')
    assert post['date'] == '2026-04-05'
    assert post['title'] == (
        "What 47 Emails a Week From My Kids' Schools Actually Looks Like"
    )


def test_blog_jsonld_keeps_apostrophes(client):
    resp = client.get('/blog/' + _FULL_ALREADY)
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    parsed = _parsed(body)
    posting = next(b for b in parsed if b.get('@type') == 'BlogPosting')
    assert "don't" in posting['headline']
    assert posting['datePublished'] == '2026-09-21'
    assert '&#39;' not in body[body.find('application/ld+json'):body.find('</script>')]


def test_pricing_jsonld_names_the_billing_period(client):
    from datetime import date

    body = client.get('/pricing').get_data(as_text=True)
    parsed = _parsed(body)
    product = next(b for b in parsed if b.get('@type') == 'Product')
    assert product['name'] == 'DailyNest'
    assert product['description']
    assert product['category'] == 'Digital subscription'
    assert product['image'] == 'https://dailynest.io/static/og-image-v2.png'
    assert product['brand'] == {'@type': 'Brand', 'name': 'DailyNest'}
    offer = product['offers']
    assert offer['price'] == '9.99'
    assert offer['priceCurrency'] == 'USD'
    assert offer['availability'] == 'https://schema.org/OnlineOnly'
    assert offer['url'] == 'https://dailynest.io/pricing'
    until = date.fromisoformat(offer['priceValidUntil'])
    assert until > date.today()
    assert 'shippingDetails' not in offer
    assert 'hasMerchantReturnPolicy' not in offer
    specs = offer['priceSpecification']
    assert isinstance(specs, list) and len(specs) == 2
    monthly, yearly = specs
    assert monthly['@type'] == 'UnitPriceSpecification'
    assert monthly['price'] == '9.99'
    assert monthly['referenceQuantity']['unitCode'] == 'MON'
    assert monthly['billingDuration']['value'] == 12
    assert monthly['billingDuration']['unitCode'] == 'MON'
    assert yearly['@type'] == 'UnitPriceSpecification'
    assert yearly['price'] == '119'
    assert yearly['referenceQuantity']['unitCode'] == 'ANN'


def test_organization_jsonld_uses_real_profiles_only(client):
    parsed = _parsed(client.get('/').get_data(as_text=True))
    org = next(b for b in parsed if b.get('@type') == 'Organization')
    assert org['name'] == 'DailyNest'
    assert org['url'] == 'https://dailynest.io'
    assert org['logo'].endswith('/static/brand/logo-horizontal.svg')
    assert org['sameAs'] == [
        'https://www.instagram.com/dailynest_ai/',
        'https://x.com/DailyNestDigest',
    ]


def test_search_titles_and_descriptions(client):
    home = client.get('/').get_data(as_text=True)
    assert '<title>School emails. One daily summary. DailyNest.</title>' in home
    assert 'name="description" content="DailyNest reads your school emails and sends one daily summary' in home

    pricing = client.get('/pricing').get_data(as_text=True)
    assert '<title>School email summary pricing | DailyNest</title>' in pricing
    assert '$9.99 a month billed annually ($119 a year)' in pricing
    assert '$12.99 a month' in pricing

    faq = client.get('/faq').get_data(as_text=True)
    assert '<title>School emails FAQ | DailyNest</title>' in faq
    assert 'school emails into one daily summary' in faq

    about = client.get('/about').get_data(as_text=True)
    assert '<title>About DailyNest | school email summary</title>' in about
    assert 'one daily summary of what your kids need' in about

    for body in (home, pricing, faq, about):
        title = re.search(r'<title>(.*?)</title>', body).group(1)
        desc = re.search(r'name="description" content="(.*?)"', body).group(1)
        assert len(title) < 60
        assert len(desc) < 155


def test_mothers_day_page_is_unchanged(client):
    body = client.get('/mothers-day').get_data(as_text=True)
    assert body.startswith('<!DOCTYPE html>') or '<title>' in body
    assert (
        '<title>Your first DailyNest briefing — see what your mornings could look like</title>'
        in body
    )
    assert 'School emails. One daily summary.' not in body.split('</title>', 1)[0]


def test_old_render_host_redirects_except_health():
    # Use the app client directly. The shared `client` fixture sets
    # SERVER_NAME to localhost, and Flask then 404s /health for any other
    # Host before the route can answer. The join-host health tests do this
    # same thing.
    import web_server as ws
    raw = ws.app.test_client()

    home = raw.get('/', headers={'Host': 'parentos-kyxr.onrender.com'})
    assert home.status_code == 301
    assert home.headers['Location'] == 'https://dailynest.io/'

    pricing = raw.get(
        '/pricing?plan=annual',
        headers={'Host': 'parentos-kyxr.onrender.com'},
    )
    assert pricing.status_code == 301
    assert pricing.headers['Location'] == 'https://dailynest.io/pricing?plan=annual'

    health = raw.get('/health', headers={'Host': 'parentos-kyxr.onrender.com'})
    assert health.status_code != 301
    assert health.status_code in (200, 503)
    assert 'Location' not in health.headers

    real = raw.get('/pricing', headers={'Host': 'dailynest.io'})
    assert real.status_code == 200


def test_llms_txt_is_plain_and_links_key_pages(client):
    resp = client.get('/llms.txt')
    assert resp.status_code == 200
    assert resp.mimetype == 'text/plain'
    body = resp.get_data(as_text=True)
    assert 'DailyNest' in body
    assert 'school emails' in body
    assert 'daily summary' in body
    for url in (
        'https://dailynest.io/',
        'https://dailynest.io/pricing',
        'https://dailynest.io/faq',
        'https://dailynest.io/about',
        'https://dailynest.io/blog',
    ):
        assert url in body
    assert '/mothers-day' not in body


def test_unversioned_static_files_revalidate_soon(client):
    resp = client.get('/static/brand/logo-horizontal.svg')
    assert resp.status_code == 200
    cache = resp.headers['Cache-Control']
    assert cache == 'public, max-age=3600, must-revalidate'
    assert 'immutable' not in cache
    logo = client.get('/static/logo.svg')
    assert logo.status_code == 200
    assert logo.headers['Cache-Control'] == 'public, max-age=3600, must-revalidate'


def test_versioned_static_files_cache_for_a_year(client):
    import web_server

    resp = client.get('/static/brand/logo-horizontal.svg?v=abc123')
    assert resp.status_code == 200
    assert resp.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    assert web_server._static_asset_is_versioned(
        '/static/app.a1b2c3d4e5.css', '')
    assert not web_server._static_asset_is_versioned('/static/logo.svg', '')
    assert not web_server._static_asset_is_versioned(
        '/static/logo-horizontal-336.png', '')


def test_font_fallback_is_not_cached(client, monkeypatch):
    import web_server

    monkeypatch.setattr(web_server, '_FONTS_CSS_CACHE', {'css': None})
    monkeypatch.setattr(web_server, '_fetch_google_fonts_css', lambda: '')
    resp = client.get('/static/fonts.css')
    assert resp.status_code == 200
    assert b'fonts unavailable' in resp.data
    cache = resp.headers['Cache-Control']
    assert 'no-store' in cache
    assert '31536000' not in cache
    assert 'immutable' not in cache


def test_sitemap_lists_full_slugs_only(client):
    body = client.get('/sitemap.xml').get_data(as_text=True)
    assert '/blog/' + _FULL_ALREADY + '</loc>' in body
    assert '/blog/' + _FULL_REVIEWED + '</loc>' in body
    for old in SLUG_REDIRECTS:
        assert '/blog/' + old + '</loc>' not in body
