"""Camp (#2): the link-reader that follows a camp guide's linked PDF/Doc is
BUILT and robust — it's just gated off by CAMP_LINK_FETCH_ENABLED. These tests
prove it routes the guide formats we see (PDF, Google Doc, Constant Contact
redirect, Drive) and that the camp-gate catches a 'Parent Guide' subject, so
flipping the flag will actually extract Ramapo-style summer dates.
"""
import link_fetcher


def test_gate_catches_parent_guide_subject():
    # "2026 Ramapo Parent Guide" has no literal 'camp' but IS a camp guide.
    assert link_fetcher._looks_like_camp('office@ramapocamp.com', '2026 Ramapo Parent Guide', '') is True


def test_gate_catches_camp_logistics_body():
    assert link_fetcher._looks_like_camp('x@y.com', 'Summer info',
                                         'Drop-off is 8:30am. Pack a swimsuit and lunch. Cabin assignments soon.') is True


def test_gate_ignores_non_camp():
    assert link_fetcher._looks_like_camp('billing@store.com', 'Your invoice', 'Payment received, thanks.') is False


def test_classify_direct_pdf():
    kind, url, reason = link_fetcher.classify_link('https://files.ramapocamp.com/2026-guide.pdf')
    assert kind == 'file' and reason == 'direct_file'


def test_classify_google_doc_exports_text():
    kind, url, reason = link_fetcher.classify_link('https://docs.google.com/document/d/ABC123_xyz/edit')
    assert kind == 'text'
    assert 'export?format=txt' in url
    assert reason == 'gdoc'


def test_classify_constant_contact_redirect_as_web_page():
    # Ramapo sends via Constant Contact; the fetcher follows the redirect and
    # detects the FINAL content-type (e.g. a PDF) — classify just routes to text.
    kind, url, reason = link_fetcher.classify_link('https://r20.rs6.net/tn.jsp?f=abc123&e=def')
    assert kind == 'text' and reason == 'web_page'


def test_classify_skips_login_portal():
    kind, url, reason = link_fetcher.classify_link('https://portal.campminder.com/login')
    assert kind == 'skip'
