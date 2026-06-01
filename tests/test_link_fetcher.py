"""Slice 1 — link_fetcher: classify + rewrite a linked-content URL before
fetching. Test cases are the REAL URLs pulled from the camp example
emails in CampEmails/ (Ramapo / Constant Contact, the Spring Lake
Google-Docs packing email, CampInTouch login portal), plus the
Drive/Dropbox/OneDrive viewer cases from the external review.

classify_link(url) -> (kind, fetch_url, reason)
  kind ∈ {'file', 'text', 'skip'}
    'file' : fetch bytes, detect type (pdf/ics/docx/xlsx/image), route to extractor
    'text' : fetch and treat the response body as text (Google Docs export, HTML page)
    'skip' : do not fetch (login portal, JS viewer, non-web scheme, asset)
  fetch_url : the URL to actually fetch (rewritten where needed), or None when skipped
  reason : a stable label for outcome instrumentation
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from link_fetcher import classify_link


# ----- direct file URLs (campspot example: PDF with a ?query) ------

def test_direct_pdf_with_query_is_file():
    kind, url, reason = classify_link(
        "https://thecampspot.com/packlist/Vega-pl.pdf?v=134146929879468253"
    )
    assert kind == "file"
    assert url == "https://thecampspot.com/packlist/Vega-pl.pdf?v=134146929879468253"
    assert reason == "direct_file"


def test_direct_ics_is_file():
    kind, url, reason = classify_link("https://camp.example.com/schedule.ics")
    assert kind == "file"
    assert reason == "direct_file"


# ----- Google Docs / Sheets → export to text (Spring Lake example) -

def test_gdoc_document_rewrites_to_export_txt():
    kind, url, reason = classify_link(
        "https://docs.google.com/document/d/1ZPDbI4BNjs-FxTCWtqaI3_inq2YzV5Si_88DyedBnIE/edit?tab=t.0#heading=h.x"
    )
    assert kind == "text"
    assert url == ("https://docs.google.com/document/d/"
                   "1ZPDbI4BNjs-FxTCWtqaI3_inq2YzV5Si_88DyedBnIE/export?format=txt")
    assert reason == "gdoc"


def test_gdoc_sharing_link_rewrites_too():
    kind, url, reason = classify_link(
        "https://docs.google.com/document/d/1J-TppEThWrOBSgdoBps2wW5nMdS_2vnTLqYha7SL6L0/edit?usp=sharing"
    )
    assert kind == "text"
    assert url.endswith("/export?format=txt")
    assert "1J-TppEThWrOBSgdoBps2wW5nMdS_2vnTLqYha7SL6L0" in url


def test_gsheet_rewrites_to_export_csv():
    kind, url, reason = classify_link(
        "https://docs.google.com/spreadsheets/d/ABC123/edit#gid=0"
    )
    assert kind == "text"
    assert url == "https://docs.google.com/spreadsheets/d/ABC123/export?format=csv"
    assert reason == "gsheet"


# ----- Drive / Dropbox / OneDrive viewer → direct download (review #1)

def test_drive_file_view_rewrites_to_download():
    kind, url, reason = classify_link(
        "https://drive.google.com/file/d/FILEID123/view?usp=sharing"
    )
    assert kind == "file"
    assert url == "https://drive.google.com/uc?export=download&id=FILEID123"
    assert reason == "gdrive"


def test_dropbox_dl0_rewrites_to_dl1():
    kind, url, reason = classify_link("https://www.dropbox.com/s/abc/guide.pdf?dl=0")
    assert kind == "file"
    assert url.endswith("dl=1")
    assert reason == "dropbox"


# ----- login portals → skip (Spring Lake CampInTouch example) ------

def test_campintouch_login_is_skip_portal():
    kind, url, reason = classify_link(
        "https://springlake.campintouch.com/v2/login/login.aspx"
    )
    assert kind == "skip"
    assert url is None
    assert reason == "portal_unsupported"


# ----- JS viewers → skip (logged so we can measure volume) ---------

def test_issuu_is_skip_viewer():
    kind, url, reason = classify_link("https://issuu.com/somecamp/docs/2026-guide")
    assert kind == "skip"
    assert reason == "viewer_unsupported"


# ----- non-web schemes + image assets → skip ----------------------

def test_mailto_and_tel_skipped():
    assert classify_link("mailto:office@camp.com")[0] == "skip"
    assert classify_link("tel:845-356-6440")[0] == "skip"


def test_tracking_pixel_image_skipped():
    kind, _, reason = classify_link("https://imgssl.constantcontact.com/letters/x/S.gif")
    assert kind == "skip"
    assert reason == "asset"


# ----- generic guide-ish page → fetch as HTML text (web-page scope)

def test_generic_page_is_text():
    kind, url, reason = classify_link("https://www.summercamp.org/parents/handbook")
    assert kind == "text"
    assert url == "https://www.summercamp.org/parents/handbook"
    assert reason == "web_page"


# ===== Round 1: SSRF guard, size cap, blob -> text extraction =========

from link_fetcher import is_safe_url, read_capped, extract_from_blob

def _resolver(mapping):
    def r(host):
        if host not in mapping:
            raise OSError("no such host")
        return mapping[host]
    return r

class TestSSRF:
    def test_public_https_allowed(self):
        assert is_safe_url("https://files.constantcontact.com/x.pdf",
                           resolver=_resolver({"files.constantcontact.com": "104.18.2.3"})) is True

    def test_http_rejected(self):
        assert is_safe_url("http://camp.org/x.pdf",
                           resolver=_resolver({"camp.org": "104.18.2.3"})) is False

    def test_loopback_rejected(self):
        assert is_safe_url("https://evil.test/x",
                           resolver=_resolver({"evil.test": "127.0.0.1"})) is False

    def test_private_10_rejected(self):
        assert is_safe_url("https://evil.test/x",
                           resolver=_resolver({"evil.test": "10.0.0.5"})) is False

    def test_metadata_ip_rejected(self):
        assert is_safe_url("https://evil.test/x",
                           resolver=_resolver({"evil.test": "169.254.169.254"})) is False

    def test_unresolvable_rejected(self):
        assert is_safe_url("https://nope.test/x", resolver=_resolver({})) is False


class TestReadCapped:
    def test_under_cap_returns_all(self):
        import io
        data, over = read_capped(io.BytesIO(b"x" * 100), cap=1000)
        assert data == b"x" * 100 and over is False

    def test_over_cap_flags_and_stops(self):
        import io
        data, over = read_capped(io.BytesIO(b"x" * 5000), cap=1000)
        assert over is True and len(data) <= 1001


class TestExtractFromBlob:
    def test_real_camp_pdf_extracts_theme_days(self):
        if not os.path.exists("CampEmails/Ramapo_Parent_Guide.pdf"):
            pytest.skip("local camp PDF fixture not present")
        raw = open("CampEmails/Ramapo_Parent_Guide.pdf", "rb").read()
        text = extract_from_blob(raw, "application/pdf", "x.pdf")
        assert "Theme Days" in text or "Tie-Dye" in text

    def test_ics_blob_extracts_prose(self):
        ics = (b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Visiting Day\r\n"
               b"DTSTART:20260803T100000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        text = extract_from_blob(ics, "text/calendar", "x.ics")
        assert "Visiting Day" in text

    def test_plain_text_passthrough(self):
        text = extract_from_blob(b"Packing list: sneakers, swimsuit", "text/plain", "")
        assert "sneakers" in text

    def test_html_stripped_to_text(self):
        html = b"<html><body><h1>Color War</h1><p>Friday July 11</p></body></html>"
        text = extract_from_blob(html, "text/html", "")
        assert "Color War" in text and "Friday July 11" in text
        assert "<h1>" not in text

    def test_garbage_pdf_fails_open(self):
        assert extract_from_blob(b"not a real pdf", "application/pdf", "x.pdf") == ""


# ===== Round 2: safe fetch (redirects + SSRF per hop + cap) + ranking =

import io as _io
from link_fetcher import fetch_content, select_candidate_links, MAX_BYTES

def _seq_get(seq):
    """Fake transport: returns canned (status, headers, BytesIO) per call."""
    calls = {'i': 0}
    def g(url):
        st, hd, by = seq[calls['i']]
        calls['i'] += 1
        return (st, hd, _io.BytesIO(by))
    return g, calls

class TestFetchContent:
    def test_success_pdf(self):
        g, _ = _seq_get([(200, {'Content-Type': 'application/pdf'}, b'%PDF-1.4 x')])
        ct, data, out = fetch_content(
            "https://files.constantcontact.com/x.pdf", http_get=g,
            resolver=_resolver({"files.constantcontact.com": "104.18.2.3"}))
        assert out == 'fetched' and data.startswith(b'%PDF') and 'pdf' in ct

    def test_follows_redirect_to_pdf(self):
        g, _ = _seq_get([
            (302, {'Location': 'https://files.constantcontact.com/real.pdf'}, b''),
            (200, {'Content-Type': 'application/pdf'}, b'%PDF-1.4')])
        ct, data, out = fetch_content(
            "https://x.rs6.net/tn.jsp?f=1", http_get=g,
            resolver=_resolver({"x.rs6.net": "104.1.1.1",
                                "files.constantcontact.com": "104.18.2.3"}))
        assert out == 'fetched' and data.startswith(b'%PDF')

    def test_ssrf_blocks_before_fetch(self):
        n = {'c': 0}
        def g(u):
            n['c'] += 1
            return (200, {}, _io.BytesIO(b''))
        ct, data, out = fetch_content("https://evil.test/x", http_get=g,
                                      resolver=_resolver({"evil.test": "127.0.0.1"}))
        assert out == 'ssrf_rejected' and n['c'] == 0

    def test_redirect_to_private_blocked(self):
        g, _ = _seq_get([(302, {'Location': 'https://internal.test/x'}, b'')])
        ct, data, out = fetch_content("https://ok.test/x", http_get=g,
            resolver=_resolver({"ok.test": "104.1.1.1", "internal.test": "10.0.0.9"}))
        assert out == 'ssrf_rejected'

    def test_redirect_limit(self):
        def g(u):
            return (302, {'Location': 'https://a.test/next'}, _io.BytesIO(b''))
        ct, data, out = fetch_content("https://a.test/x", http_get=g,
                                      resolver=_resolver({"a.test": "104.1.1.1"}))
        assert out == 'redirect_limit'

    def test_oversize_rejected(self):
        g, _ = _seq_get([(200, {'Content-Type': 'application/pdf'}, b'x' * (MAX_BYTES + 10))])
        ct, data, out = fetch_content("https://big.test/x.pdf", http_get=g,
                                      resolver=_resolver({"big.test": "104.1.1.1"}))
        assert out == 'oversize'


class TestSelectLinks:
    def test_ranks_guide_excludes_offtopic_dedups(self):
        html = '''
        <a href="https://camp.org/unsubscribe">Unsubscribe</a>
        <a href="https://docs.google.com/document/d/AAA/edit">Parent Handbook</a>
        <a href="https://docs.google.com/document/d/AAA/edit?tab=t.0#h">Packing for Camp</a>
        <a href="https://camp.org/corporate"><img alt="Corporate Events"></a>
        <a href="https://thecampspot.com/x/Vega-pl.pdf?v=1"><img alt="2026 Packing List"></a>
        '''
        links = select_candidate_links(html, max_links=3)
        assert any('thecampspot.com' in u for u in links)
        assert any('docs.google.com/document/d/AAA' in u for u in links)
        assert not any('unsubscribe' in u.lower() for u in links)
        assert not any('corporate' in u.lower() for u in links)
        assert sum(1 for u in links if 'AAA' in u) == 1  # the two AAA links dedup

    def test_caps_at_max_links(self):
        html = ''.join(
            f'<a href="https://camp.org/guide{i}.pdf">Schedule {i}</a>' for i in range(8))
        assert len(select_candidate_links(html, max_links=3)) == 3


# ===== Round 3: orchestrator (camp-gate + fetch + extract + log) ======

from link_fetcher import fetch_linked_camp_content

class TestOrchestrator:
    def test_camp_email_with_gdoc_fetches_text(self):
        html = ('<a href="https://docs.google.com/document/d/AAA/edit">Parent Handbook</a>'
                ' — camp packing info')
        g, _ = _seq_get([(200, {'Content-Type': 'text/plain'},
                          b'Pack: sneakers, swimsuit, 2 towels. Visiting Day Aug 3.')])
        text, outcomes = fetch_linked_camp_content(
            html, sender='office@ramapocamp.com', subject='2026 Packing',
            http_get=g, resolver=_resolver({'docs.google.com': '142.250.1.1'}))
        assert 'sneakers' in text and 'Visiting Day' in text
        assert any(o['reason'] == 'gdoc' and o['chars'] > 0 for o in outcomes)

    def test_non_camp_email_skipped_entirely(self):
        html = '<a href="https://docs.google.com/document/d/Z/edit">Quarterly Report</a> board meeting'
        g, _ = _seq_get([(200, {'Content-Type': 'text/plain'}, b'x')])
        text, outcomes = fetch_linked_camp_content(
            html, sender='ceo@biz.com', subject='Q3 numbers',
            http_get=g, resolver=_resolver({'docs.google.com': '142.250.1.1'}))
        assert text == '' and outcomes == []

    def test_portal_link_logged_not_fetched(self):
        html = ('<a href="https://springlake.campintouch.com/v2/login/login.aspx">CampInTouch</a>'
                ' overdue camper forms')
        n = {'c': 0}
        def g(u):
            n['c'] += 1
            return (200, {}, _io.BytesIO(b''))
        text, outcomes = fetch_linked_camp_content(
            html, sender='x@gmail.com', subject='Overdue Camper Forms',
            http_get=g, resolver=_resolver({}))
        assert text == ''
        assert any(o['reason'] == 'portal_unsupported' for o in outcomes)
        assert n['c'] == 0


# ===== Principle: check EVERY content link for dates (don't pre-judge) =

class TestChecksEveryContentLink:
    def test_all_distinct_doc_links_checked_not_just_top_3(self):
        # Five distinct content links with un-guide-y labels + two off-topic.
        html = '''
        <a href="https://camp.org/a.pdf">Letter</a>
        <a href="https://docs.google.com/document/d/B1/edit">Handbook</a>
        <a href="https://docs.google.com/document/d/C2/edit">Electronics Policy</a>
        <a href="https://camp.org/d.pdf">click here</a>
        <a href="https://camp.org/e.docx">More info</a>
        <a href="https://camp.org/unsubscribe">Unsubscribe</a>
        <a href="https://facebook.com/camp">Facebook</a>
        '''
        links = select_candidate_links(html)  # default cap (8)
        # all five content links are checked, regardless of label
        for frag in ('a.pdf', 'document/d/B1', 'document/d/C2', 'd.pdf', 'e.docx'):
            assert any(frag in u for u in links), f"{frag} was dropped"
        # non-content still excluded
        assert not any('unsubscribe' in u.lower() or 'facebook' in u.lower() for u in links)


# ===== Slice 2: flag-gated, fail-open body augmentation ===============

from link_fetcher import augment_body_with_camp_links

class TestAugmentBody:
    def test_appends_linked_camp_content_when_enabled(self):
        body = ('<a href="https://docs.google.com/document/d/HB/edit">Parent Handbook</a>'
                ' — camp packing')
        g, _ = _seq_get([(200, {'Content-Type': 'text/plain'},
                          b'Opening Day Sat June 27. Visiting Day Fri July 24.')])
        out = augment_body_with_camp_links(
            body, sender='noreply@campvega.com', subject='Packing',
            http_get=g, resolver=_resolver({'docs.google.com': '142.250.1.1'}),
            enabled=True)
        assert body in out                      # original preserved
        assert 'Opening Day' in out and 'Visiting Day' in out

    def test_noop_when_flag_disabled(self):
        body = '<a href="https://docs.google.com/document/d/HB/edit">Handbook</a> camp'
        def boom(u):
            raise AssertionError("must not fetch when disabled")
        out = augment_body_with_camp_links(body, sender='x@campvega.com',
                                           subject='x', http_get=boom, enabled=False)
        assert out == body

    def test_fail_open_on_fetch_error(self):
        body = 'camp packing <a href="https://docs.google.com/document/d/HB/edit">Handbook</a>'
        def boom(u):
            raise RuntimeError("network down")
        out = augment_body_with_camp_links(
            body, sender='x@campvega.com', subject='x', http_get=boom,
            resolver=_resolver({'docs.google.com': '142.250.1.1'}), enabled=True)
        assert out == body                       # fail-open: unchanged

    def test_noop_for_non_camp_email(self):
        body = '<a href="https://docs.google.com/document/d/HB/edit">Q3 report</a> board meeting'
        g, _ = _seq_get([(200, {'Content-Type': 'text/plain'}, b'numbers')])
        out = augment_body_with_camp_links(
            body, sender='ceo@biz.com', subject='Q3', http_get=g,
            resolver=_resolver({'docs.google.com': '142.250.1.1'}), enabled=True)
        assert out == body
