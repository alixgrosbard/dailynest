"""Public-page search fixes: redirects, llms.txt, and JSON-LD that parses."""

import html as html_lib
import json
import re

from blog_posts import (
    BLOG_POSTS, SLUG_REDIRECTS, get_post_by_slug, rewrite_old_school_emails_links,
)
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


def test_mothers_day_title_has_no_em_dash(client):
    body = client.get('/mothers-day').get_data(as_text=True)
    assert body.startswith('<!DOCTYPE html>') or '<title>' in body
    assert '<title>Your first DailyNest briefing: see your mornings</title>' in body
    assert 'School emails. One daily summary.' not in body.split('</title>', 1)[0]


_EXTRA_PUBLIC_PATHS = (
    '/mothers-day', '/mothers-day-v2', '/mothers-day-v2/connect', '/picture-day',
    '/launch', '/remember', '/switch/maple', '/back-to-school',
)
_ORIGIN = 'https://dailynest.io'
_EM_DASHES = ('\u2014', '&mdash;', '&#8212;', '&#x2014;')


def _public_paths(client):
    sitemap = client.get('/sitemap.xml').get_data(as_text=True)
    paths = []
    for loc in re.findall(r'<loc>(.*?)</loc>', sitemap):
        assert loc.startswith(_ORIGIN), loc
        paths.append(loc[len(_ORIGIN):] or '/')
    for extra in _EXTRA_PUBLIC_PATHS:
        if extra not in paths:
            paths.append(extra)
    return paths


def _get_public(client, path):
    resp = client.get(path)
    assert resp.status_code == 200, (path, resp.status_code)
    assert 'text/html' in resp.content_type, (path, resp.content_type)
    return resp.get_data(as_text=True)


def _head(body):
    return body.split('</head>', 1)[0]


def _meta(head, attr, name):
    m = re.search(
        r'<meta\s+' + attr + r'="' + re.escape(name) + r'"\s+content="(.*?)"', head,
        re.DOTALL,
    )
    return m.group(1) if m else None


def test_public_pages_canonicalize_to_themselves(client, monkeypatch):
    monkeypatch.setenv('BACK_TO_SCHOOL_ENABLED', '1')
    for path in _public_paths(client):
        body = _get_public(client, path)
        m = re.search(r'<link rel="canonical" href="(.*?)"', _head(body))
        assert m, (path, 'no canonical link')
        href = m.group(1).split('?', 1)[0]
        want = _ORIGIN if path == '/' else _ORIGIN + path
        assert href == want, (path, href)


def test_privacy_and_terms_use_webpage_jsonld(client):
    for path, name in (('/privacy', 'Privacy Policy'), ('/terms', 'Terms of Service')):
        body = _get_public(client, path)
        url = _ORIGIN + path
        canonical = re.search(r'<link rel="canonical" href="(.*?)"', body).group(1)
        assert canonical.split('?', 1)[0] == url, (path, canonical)
        parsed = _parsed(body)
        assert not any(b.get('@type') == 'SoftwareApplication' for b in parsed), path
        page = next((b for b in parsed if b.get('@type') == 'WebPage'), None)
        assert page is not None, path
        assert page['url'] == url
        assert page['name'] == name


def test_public_titles_and_meta_stay_short(client, monkeypatch):
    monkeypatch.setenv('BACK_TO_SCHOOL_ENABLED', '1')
    for path in _public_paths(client):
        head = _head(_get_public(client, path))
        title = re.search(r'<title>(.*?)</title>', head, re.DOTALL)
        strings = {}
        if title:
            strings['title'] = (title.group(1), 60)
        for label, attr, name, limit in (
            ('description', 'name', 'description', 160),
            ('og:description', 'property', 'og:description', 160),
            ('twitter:description', 'name', 'twitter:description', 160),
            ('og:title', 'property', 'og:title', 60),
            ('twitter:title', 'name', 'twitter:title', 60),
        ):
            value = _meta(head, attr, name)
            if value is not None:
                strings[label] = (value, limit)
        for label, (value, limit) in strings.items():
            text = html_lib.unescape(value)
            assert len(text) <= limit, (path, label, len(text), text)
            lowered = value.lower() + text.lower()
            assert not any(d.lower() in lowered for d in _EM_DASHES), (path, label, text)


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
    # The unfinished back-to-school roundup is taken down by a redirect.
    assert '/blog/' + _FULL_REVIEWED + '</loc>' not in body
    for old in SLUG_REDIRECTS:
        assert '/blog/' + old + '</loc>' not in body


_OLD_EMAILS = 'too-many-school-emails'
_NEW_EMAILS = 'too-many-school-emails-heres-what-actually-helps'


def _old_urls_redirect(client):
    for path in ('/blog/' + _OLD_EMAILS, '/blog/' + _OLD_EMAILS + '/'):
        resp = client.get(path)
        assert resp.status_code == 301, path
        loc = resp.headers['Location']
        assert loc.endswith('/blog/' + _NEW_EMAILS), loc
        assert not loc.endswith('/')


def test_old_school_emails_url_redirects_with_and_without_slash(client):
    _old_urls_redirect(client)


def test_old_school_emails_redirect_beats_git_entry_and_overlay(client):
    import blog_live

    assert any(p['slug'] == _OLD_EMAILS and p['date'] == '2026-04-05'
               for p in BLOG_POSTS)
    blog_live.save_overlay_entry({
        'slug': _OLD_EMAILS,
        'title': 'Overlay copy of the old post',
        'date': '2026-10-01',
        'meta_description': 'Overlay row that must never be served.',
        'content': '<p>Overlay body.</p>',
    })
    _old_urls_redirect(client)
    body = client.get('/sitemap.xml').get_data(as_text=True)
    assert 'https://dailynest.io/blog/' + _OLD_EMAILS + '</loc>' not in body
    index = client.get('/blog').get_data(as_text=True)
    assert 'Overlay copy of the old post' not in index


def test_sitemap_drops_old_school_emails_url_but_lists_the_guide(client):
    body = client.get('/sitemap.xml').get_data(as_text=True)
    assert 'https://dailynest.io/blog/' + _OLD_EMAILS + '</loc>' not in body
    assert 'https://dailynest.io/blog/' + _OLD_EMAILS + '/</loc>' not in body
    assert 'https://dailynest.io/blog/' + _NEW_EMAILS + '</loc>' in body


def test_blog_index_drops_old_school_emails_link_but_lists_the_guide(client):
    body = client.get('/blog').get_data(as_text=True)
    for old in ('/blog/' + _OLD_EMAILS, '/blog/' + _OLD_EMAILS + '/'):
        assert 'href="' + old + '"' not in body
    assert 'href="/blog/' + _NEW_EMAILS + '"' in body


def test_old_post_stays_in_get_all_posts_for_the_content_engine():
    assert get_post_by_slug(_OLD_EMAILS) is not None


def test_new_guide_body_has_no_self_or_old_links(client):
    body = client.get('/blog/' + _NEW_EMAILS).get_data(as_text=True)
    article = body.split('class="blog-content"', 1)[1]
    assert 'href="/blog/' + _NEW_EMAILS not in article
    assert 'href="/blog/' + _OLD_EMAILS + '"' not in article
    assert 'href="/blog/' + _OLD_EMAILS + '/"' not in article


def test_overlay_guide_html_with_old_link_is_unwrapped(client):
    import blog_live

    blog_live.save_overlay_entry({
        'slug': 'overlay-links-probe',
        'title': 'Overlay links probe',
        'date': '2026-10-02',
        'meta_description': 'Probe.',
        'content': '<p>See <a href="/blog/' + _OLD_EMAILS + '">the count</a>.</p>',
    })
    body = client.get('/blog/overlay-links-probe').get_data(as_text=True)
    article = body.split('class="blog-content"', 1)[1]
    assert 'href="/blog/' + _NEW_EMAILS + '"' in article
    assert 'href="/blog/' + _OLD_EMAILS + '"' not in article


def test_rewriter_points_other_posts_at_the_guide():
    new_path = '/blog/' + _NEW_EMAILS
    out = rewrite_old_school_emails_links(
        '<p><a href="/blog/too-many-school-emails">the count</a></p>', 'other')
    assert 'href="' + new_path + '"' in out and '>the count</a>' in out
    out = rewrite_old_school_emails_links(
        "<a href='/blog/too-many-school-emails/'>x</a>", 'other')
    assert "href='" + new_path + "'" in out
    out = rewrite_old_school_emails_links(
        '<a class="c" href="https://www.dailynest.io/blog/too-many-school-emails/?a=1#t">x</a>',
        'other')
    assert 'href="https://www.dailynest.io' + new_path + '?a=1#t"' in out
    out = rewrite_old_school_emails_links(
        '<a href="https://dailynest.io/blog/too-many-school-emails">the count</a>',
        'other')
    assert 'href="https://dailynest.io' + new_path + '"' in out
    assert 'the count' in out


def test_rewriter_unwraps_old_link_inside_the_guide():
    out = rewrite_old_school_emails_links(
        '<p>Read <a href="/blog/too-many-school-emails/">that <em>breakdown</em></a>.</p>',
        _NEW_EMAILS)
    assert out == '<p>Read that <em>breakdown</em>.</p>'
    assert '<a' not in out and _NEW_EMAILS not in out


def test_rewriter_leaves_new_slug_and_foreign_links_alone():
    html = ('<a href="/blog/' + _NEW_EMAILS + '">a</a> '
            '<a href="/blog/' + _NEW_EMAILS + '/">b</a> '
            '<a href="https://example.com/blog/too-many-school-emails">c</a>')
    assert rewrite_old_school_emails_links(html, 'other') == html
    assert rewrite_old_school_emails_links(html, _NEW_EMAILS) == html
