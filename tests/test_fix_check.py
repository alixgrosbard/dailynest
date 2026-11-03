"""The overnight "are our fixes holding?" check and its report section.

Everything is faked: no Notion, no Resend, no model, no network.
"""

import json
import sqlite3
from datetime import date, datetime

import pytest

import business_report as report
import fix_check as fc


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------

class _Ctx:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *args):
        return False


class DB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self._connection = lambda: _Ctx(self.conn)


def _page(pid, title, summary="Parents saw it.", when="2026-09-30", status="Live",
          kind="Fix shipped", edited="2026-09-29T12:00:00.000Z"):
    return {"id": pid, "title": title, "last_edited_time": edited,
            "properties": {"What": title, "AI Summary": summary, "Date": when,
                           "Status": status, "Type": kind}}


REPORT_DAY = date(2026, 9, 30)


def _et(hour, minute=0, day=1, month=10):
    return datetime(2026, month, day, hour, minute, tzinfo=fc.ET)


def _row(n, email=None):
    return {"user_id": f"u{n}", "email": email or f"fam{n}@example.com",
            "sent_at": "2026-09-30 12:00:00", "resend_message_id": f"r{n}",
            "delivery_status": "delivered"}


def _fetch_for(texts):
    """fetch_email fake: receipt id -> provider payload with that letter."""
    def fetch(rid):
        text = texts.get(rid)
        if text is None:
            return None
        return {"id": rid, "html": f"<html><body><p>{text}</p></body></html>"}
    return fetch


class _Notion:
    """Stands in for NotionClient: no `_client`, so trends._query uses the
    plain query_database_pages path."""
    def __init__(self, pages):
        self.pages = pages
        self.calls = 0

    def query_database_pages(self, database_id=None):
        self.calls += 1
        return self.pages


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("MORNING_REPORT_ENABLED", "1")
    monkeypatch.delenv("FIX_CHECK_ENABLED", raising=False)


# ---------------------------------------------------------------------------
# the checklist
# ---------------------------------------------------------------------------

def test_checklist_keeps_only_live_fixes_in_the_window_and_marks_new_vs_older():
    pages = [
        _page("a", "Fixed A", when="2026-09-29"),                       # NEW
        _page("b", "Fixed B", when="2026-09-25", status="Verified"),     # NEW (5 days)
        _page("c", "Fixed C", when="2026-09-24", status="Shipped"),      # OLDER (6 days)
        _page("d", "Fixed D", when="2026-08-02"),                        # OLDER, 59 days
        _page("e", "Too old", when="2026-07-30"),                        # 62 days: out
        _page("f", "Merged only", status="Merged"),
        _page("g", "Reverted", status="Reverted"),
        _page("h", "Verifying", status="Verifying"),
        _page("i", "An insight", status="Insight"),
        _page("j", "Not a fix", kind="Discovery"),
        _page("k", "Revert type", kind="Revert"),
        _page("l", "Dated after the report day", when="2026-10-01"),
        _page("m", "Went live after those letters", when="2026-09-28",
              edited="2026-10-01T06:00:00.000Z"),
        # Flipped to Live by the deploy partway through the report day: that
        # morning's letters may predate it, so it waits for the next night.
        _page("n", "Went live during the report day", when="2026-09-28",
              edited="2026-09-30T20:44:00.000Z"),
    ]
    items = fc.build_checklist(pages, REPORT_DAY)
    assert [i["title"] for i in items] == ["Fixed A", "Fixed B", "Fixed C", "Fixed D"]
    assert [i["n"] for i in items] == [1, 2, 3, 4]
    assert [i["new"] for i in items] == [True, True, False, False]
    assert items[0]["page_id"] == "a" and items[0]["summary"] == "Parents saw it."


def test_checklist_is_capped_at_sixty_newest_first():
    pages = [_page(f"p{n}", f"Fix {n:03d}", when=f"2026-09-{(n % 28) + 1:02d}")
             for n in range(80)]
    items = fc.build_checklist(pages, REPORT_DAY)
    assert len(items) == 60
    dates = [i["date"] for i in items]
    assert dates == sorted(dates, reverse=True)


def test_checklist_lines_are_numbered_with_title_and_summary():
    items = fc.build_checklist([_page("a", "Fixed A", "Dates were wrong.")], REPORT_DAY)
    assert fc.checklist_lines(items) == ["fix 1: Fixed A — Dates were wrong."]


# ---------------------------------------------------------------------------
# quote proof
# ---------------------------------------------------------------------------

ITEMS = fc.build_checklist([_page("a", "Fixed A"), _page("b", "Fixed B", when="2026-09-01")],
                           REPORT_DAY)
LETTER = "Today: Jack has soccer practice   at 4pm. RSVP for Lucie's party is due Friday."


def test_verified_quote_is_kept_and_normalised_for_whitespace_and_case():
    raw = [{"fix": 1, "quote": "jack has SOCCER practice at 4pm", "why": "Time again wrong."}]
    hits = fc.verify_hits(raw, ITEMS, LETTER)
    assert len(hits) == 1
    assert hits[0]["fix"] == 1 and hits[0]["page_id"] == "a"
    assert hits[0]["title"] == "Fixed A"


def test_made_up_short_and_out_of_range_findings_are_dropped():
    raw = [
        {"fix": 1, "quote": "Jack has swim practice at 9pm", "why": "made up"},
        {"fix": 2, "quote": "RSVP for Lucie", "why": "too short"},        # 14 chars? see below
        {"fix": 2, "quote": "due Friday", "why": "short"},                # 10 chars
        {"fix": 9, "quote": "RSVP for Lucie's party is due Friday", "why": "no such fix"},
        {"fix": 0, "quote": "RSVP for Lucie's party is due Friday", "why": "no such fix"},
        {"fix": True, "quote": "RSVP for Lucie's party is due Friday", "why": "bool"},
        {"fix": "x", "quote": "RSVP for Lucie's party is due Friday", "why": "nan"},
        "not a dict",
    ]
    hits = fc.verify_hits(raw, ITEMS, LETTER)
    # "RSVP for Lucie" is 14 characters and really is in the letter, so it is
    # the one that is allowed; the short, made-up and out-of-range ones are not.
    assert [h["fix"] for h in hits] == [2]
    assert hits[0]["quote"] == "RSVP for Lucie"


def test_a_quote_just_under_twelve_characters_is_dropped():
    assert fc.verify_hits([{"fix": 1, "quote": "RSVP for Luc"}], ITEMS, LETTER)[0]["fix"] == 1
    assert fc.verify_hits([{"fix": 1, "quote": "RSVP for Lu"}], ITEMS, LETTER) == []


def test_one_hit_per_fix_and_numeric_strings_are_accepted():
    raw = [{"fix": "1", "quote": "Jack has soccer practice"},
           {"fix": 1, "quote": "RSVP for Lucie's party"}]
    hits = fc.verify_hits(raw, ITEMS, LETTER)
    assert len(hits) == 1 and hits[0]["quote"] == "Jack has soccer practice"


def test_reply_parsing_accepts_fenced_json_and_rejects_garbage():
    assert fc._parse_reply('```json\n{"came_back": []}\n```') == []
    assert fc._parse_reply('Sure: {"came_back":[{"fix":1}]}') == [{"fix": 1}]
    assert fc._parse_reply([{"fix": 1}]) == [{"fix": 1}]
    assert fc._parse_reply("no json here") is None
    assert fc._parse_reply(None) is None
    assert fc._parse_reply({"other": 1}) is None


# ---------------------------------------------------------------------------
# the tick
# ---------------------------------------------------------------------------

def _notion_with_fixes():
    return _Notion([_page("a", "Fixed A", when="2026-09-29"),
                    _page("b", "Fixed B", when="2026-09-01")])


def _run(db, rows, texts, reader, now=None, notion=None, monkeypatch=None):
    return fc.run_fix_check_tick(
        db, now or _et(2, 15), notion_client=notion or _notion_with_fixes(),
        fetch_email=_fetch_for(texts), reader=reader)


def test_tick_checks_each_letter_once_and_stores_only_verified_quotes(monkeypatch):
    db = DB()
    rows = [_row(1), _row(2)]
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: rows)
    texts = {"r1": "Jack has soccer practice at 4pm on Tuesday.",
             "r2": "Everything here is fine and ordinary today."}
    seen = []

    def reader(items, visible, timeout):
        seen.append(visible)
        if "soccer" in visible:
            return json.dumps({"came_back": [
                {"fix": 1, "quote": "Jack has soccer practice at 4pm", "why": "wrong time"},
                {"fix": 2, "quote": "this is not in the letter at all", "why": "made up"}]})
        return json.dumps({"came_back": []})

    out = _run(db, rows, texts, reader)
    assert out["status"] == "complete"
    assert out["letters_checked"] == 2 and out["attempted"] == 2 and out["failed"] == 0
    assert len(seen) == 2
    stored = db.conn.execute(
        "SELECT receipt_id, status, hits_json FROM fix_check_results ORDER BY receipt_id").fetchall()
    assert [r[0] for r in stored] == ["r1", "r2"]
    assert [h["quote"] for h in json.loads(stored[0][2])] == ["Jack has soccer practice at 4pm"]
    assert json.loads(stored[1][2]) == []
    # No letter body is stored anywhere.
    dump = " ".join(str(v) for t in ("fix_check_results", "fix_check_checklists")
                    for row in db.conn.execute(f"SELECT * FROM {t}") for v in row)
    assert "Everything here is fine" not in dump


def test_a_stored_receipt_is_not_read_again(monkeypatch):
    db = DB()
    rows = [_row(1), _row(2)]
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: rows)
    texts = {"r1": "A perfectly ordinary letter body.", "r2": "Another ordinary letter body."}
    calls = []

    def reader(items, visible, timeout):
        calls.append(visible)
        return {"came_back": []}

    notion = _notion_with_fixes()
    _run(db, rows, texts, reader, notion=notion)
    assert len(calls) == 2
    out = _run(db, rows, texts, reader, now=_et(2, 30), notion=notion)
    assert len(calls) == 2           # nothing re-read
    assert out["attempted"] == 0 and out["status"] == "complete"
    # The night's checklist is frozen: Notion is read once, not once per tick.
    assert notion.calls == 1


def test_tick_resumes_where_it_stopped_when_the_letter_cap_is_hit(monkeypatch):
    db = DB()
    rows = [_row(n) for n in range(1, 46)]
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: rows)
    texts = {f"r{n}": f"Ordinary letter number {n} with plain words." for n in range(1, 46)}

    def reader(items, visible, timeout):
        return {"came_back": []}

    first = _run(db, rows, texts, reader)
    assert first["attempted"] == 40 and first["status"] == "partial"
    assert first["letters_checked"] == 40
    second = _run(db, rows, texts, reader, now=_et(2, 30))
    assert second["attempted"] == 5 and second["status"] == "complete"
    assert second["letters_checked"] == 45


def test_a_failed_read_is_retried_a_few_times_then_left(monkeypatch):
    db = DB()
    rows = [_row(1)]
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: rows)
    texts = {"r1": "An ordinary letter body for the reader."}

    def broken(items, visible, timeout):
        raise RuntimeError("model down")

    notion = _notion_with_fixes()
    for minute in (0, 15, 30, 45):
        out = _run(db, rows, texts, broken, now=_et(2, minute), notion=notion)
    assert out["attempted"] == 0     # third attempt was the last
    row = db.conn.execute("SELECT status, attempts, hits_json FROM fix_check_results").fetchone()
    assert row == ("failed", 3, "[]")
    assert out["status"] == "partial" and out["letters_checked"] == 0


def test_tick_runs_only_between_two_and_three_et(monkeypatch):
    db = DB()
    monkeypatch.setattr(fc.prepare, "_collect_rows",
                        lambda *a: pytest.fail("must not collect outside the window"))
    for hour, minute in ((1, 59), (3, 0), (9, 30)):
        out = fc.run_fix_check_tick(db, _et(hour, minute))
        assert out["status"] == "outside_window"
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: [])
    assert fc.run_fix_check_tick(db, _et(2, 0), notion_client=_notion_with_fixes())["status"] != "outside_window"
    assert fc.run_fix_check_tick(db, _et(2, 59), notion_client=_notion_with_fixes())["status"] != "outside_window"


def test_kill_switch_and_morning_report_gate(monkeypatch):
    db = DB()
    monkeypatch.setattr(fc.prepare, "_collect_rows",
                        lambda *a: pytest.fail("must not collect while off"))
    for off in ("0", "false", "off", "no"):
        monkeypatch.setenv("FIX_CHECK_ENABLED", off)
        assert fc.run_fix_check_tick(db, _et(2, 15))["status"] == "disabled"
    monkeypatch.delenv("FIX_CHECK_ENABLED")
    monkeypatch.setenv("MORNING_REPORT_ENABLED", "0")
    assert fc.run_fix_check_tick(db, _et(2, 15))["status"] == "disabled"
    monkeypatch.delenv("MORNING_REPORT_ENABLED")
    assert fc.run_fix_check_tick(db, _et(2, 15))["status"] == "disabled"


def test_unset_switch_means_on_and_other_values_mean_on():
    assert fc.enabled() is True


def test_notion_unreadable_is_unavailable_never_fine(monkeypatch):
    db = DB()
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: [_row(1)])

    class Broken:
        def query_database_pages(self, database_id=None):
            raise RuntimeError("notion down")

    out = fc.run_fix_check_tick(db, _et(2, 15), notion_client=Broken(),
                                fetch_email=_fetch_for({}), reader=lambda *a: {"came_back": []})
    assert out["status"] == "unavailable"
    assert fc.read_fix_check(db, "2026-09-30")["status"] == "unavailable"


def test_tick_never_raises(monkeypatch):
    def boom(*args):
        raise RuntimeError("db exploded")

    monkeypatch.setattr(fc.prepare, "_collect_rows", boom)
    out = fc.run_fix_check_tick(DB(), _et(2, 15), notion_client=_notion_with_fixes())
    assert out["status"] in ("error", "unavailable")


def test_letter_fetched_from_the_provider_is_used_and_a_wrong_receipt_fails(monkeypatch):
    db = DB()
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: [_row(1)])
    seen = []

    def fetch(rid):
        return {"id": "someone-else", "html": "<p>Jack has soccer practice at 4pm</p>"}

    out = fc.run_fix_check_tick(db, _et(2, 15), notion_client=_notion_with_fixes(),
                                fetch_email=fetch,
                                reader=lambda i, v, t: seen.append(v) or {"came_back": []})
    assert seen == [] and out["failed"] == 1


# ---------------------------------------------------------------------------
# the read side
# ---------------------------------------------------------------------------

def _seed_night(monkeypatch, db, rows, texts, reader, notion=None):
    monkeypatch.setattr(fc.prepare, "_collect_rows", lambda *a: rows)
    return _run(db, rows, texts, reader, notion=notion)


def _came_back_reader(items, visible, timeout):
    hits = []
    if "soccer" in visible:
        hits.append({"fix": 1, "quote": "Jack has soccer practice at 4pm", "why": "x"})
    if "recital" in visible:
        hits.append({"fix": 2, "quote": "Lucie has a ballet recital Friday", "why": "y"})
    return {"came_back": hits}


def test_read_groups_by_fix_counts_families_and_orders_new_first(monkeypatch):
    db = DB()
    rows = [_row(1), _row(2), _row(3), _row(4)]
    texts = {
        "r1": "Jack has soccer practice at 4pm and a recital note.",
        "r2": "Jack has soccer practice at 4pm again.",
        "r3": "Lucie has a ballet recital Friday at noon.",
        "r4": "Nothing odd about this letter whatsoever.",
    }
    _seed_night(monkeypatch, db, rows, texts, _came_back_reader)
    out = fc.read_fix_check(db, "2026-09-30")
    assert out["status"] == "complete"
    assert out["letters_checked"] == 4 and out["letters_total"] == 4
    assert out["checklist"] == {"new": 1, "older": 1}
    titles = [g["fix"] for g in out["came_back"]]
    assert titles == ["Fixed A", "Fixed B"]            # NEW before OLDER
    first = out["came_back"][0]
    assert first["new"] is True and first["families"] == 2
    assert {e["family"] for e in first["examples"]} == {"fam1", "fam2"}
    assert out["came_back"][1]["new"] is False and out["came_back"][1]["families"] == 1


def test_read_orders_by_most_families_within_new_and_older():
    db = DB()
    _ensure_manual(db)
    items = [
        {"n": 1, "page_id": "a", "title": "Few", "summary": "", "date": "2026-09-29", "new": True},
        {"n": 2, "page_id": "b", "title": "Many", "summary": "", "date": "2026-09-28", "new": True},
        {"n": 3, "page_id": "c", "title": "Older many", "summary": "", "date": "2026-08-01", "new": False},
    ]
    _put(db, "2026-09-30", items, 5)
    q = "a quote that is long enough"
    _result(db, "r1", "x1@e.com", [{"page_id": "a", "title": "Few", "quote": q}])
    for n, who in enumerate(("x1", "x2", "x3")):
        _result(db, f"m{n}", f"{who}@e.com", [{"page_id": "b", "title": "Many", "quote": q}])
    for n, who in enumerate(("x1", "x2", "x3", "x4")):
        _result(db, f"o{n}", f"{who}@e.com", [{"page_id": "c", "title": "Older many", "quote": q}])
    # r1 and the m/o letters share receipt space only by id; make the total 8.
    out = fc.read_fix_check(db, "2026-09-30")
    assert [g["fix"] for g in out["came_back"]] == ["Many", "Few", "Older many"]


def test_read_is_partial_when_not_every_letter_was_read(monkeypatch):
    db = DB()
    rows = [_row(1), _row(2)]
    texts = {"r1": "A calm ordinary letter about the week."}      # r2 cannot be fetched
    _seed_night(monkeypatch, db, rows, texts, lambda i, v, t: {"came_back": []})
    out = fc.read_fix_check(db, "2026-09-30")
    assert out["status"] == "partial"
    assert out["letters_checked"] == 1 and out["letters_total"] == 2


def test_read_is_unavailable_when_the_check_never_ran_or_read_nothing(monkeypatch):
    db = DB()
    assert fc.read_fix_check(db, "2026-09-30")["status"] == "unavailable"
    rows = [_row(1)]
    _seed_night(monkeypatch, db, rows, {}, lambda i, v, t: {"came_back": []})
    out = fc.read_fix_check(db, "2026-09-30")
    assert out["status"] == "unavailable" and out["letters_checked"] == 0
    assert fc.read_fix_check(object(), "2026-09-30")["status"] == "unavailable"


def _ensure_manual(db):
    fc._ensure_schema(db)


def _put(db, day, items, total):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO fix_check_checklists VALUES (?,?,?,?,?)",
            (day, "h1", json.dumps(items), total, "now"))
        conn.commit()


def _result(db, rid, email, hits):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO fix_check_results VALUES (?,?,?,?,?,?,?,?)",
            (rid, "h1", "2026-09-30", email, "complete", 1, json.dumps(hits), "now"))
        conn.commit()


# ---------------------------------------------------------------------------
# the report section
# ---------------------------------------------------------------------------

def _section(text, title="Are our fixes holding?"):
    blocks = text.split("\n\n")
    for block in blocks:
        if block.startswith(title + "\n"):
            return block.splitlines()[1:]
    return None


def _render_text(fix_check):
    data = {"report_date": "2026-09-30", "delivery": {"status": "unavailable"},
            "engagement": {}, "activation": {"status": "unavailable"},
            "finances": {"status": "unavailable"}}
    _subject, html, text = report._render(
        data, {"status": "unavailable"}, {"status": "unavailable"},
        trends={"status": "unavailable"}, work={"status": "unavailable"},
        fix_check=fix_check)
    return html, text


def _check(status="complete", checked=80, total=80, new=3, older=12, came_back=()):
    return {"status": status, "letters_checked": checked, "letters_total": total,
            "checklist": {"new": new, "older": older}, "came_back": list(came_back)}


def _hit(title, new, families, family="alice", quote="Jack has soccer at 4pm"):
    return {"fix": title, "new": new, "families": families,
            "examples": [{"family": family, "quote": quote}]}


def test_section_sits_right_after_changes_shipped_this_week():
    _html, text = _render_text(_check())
    heads = [b.splitlines()[0] for b in text.split("\n\n")]
    assert heads.index("Are our fixes holding?") == heads.index("Changes shipped this week") + 1


def test_came_back_wording_and_holding_line():
    _html, text = _render_text(_check(came_back=[
        _hit("Wrong time on practices", True, 2, "alice"),
        _hit("Old fix", False, 1, "bob", "Lucie has dance Friday")]))
    lines = _section(text)
    assert lines[0] == ('• Came back: Wrong time on practices. Seen in 2 families '
                        'yesterday, e.g. alice: "Jack has soccer at 4pm".')
    assert lines[1] == ('• Came back: Old fix. Seen in 1 family '
                        'yesterday, e.g. bob: "Lucie has dance Friday".')
    # Only fixes with no verified hit count as holding: 3-1 new, 12-1 older.
    assert lines[2] == "• 2 fixes from this week and 11 older ones still holding in 80 letters."
    assert len(lines) == 3


def test_more_than_five_came_back_adds_an_and_more_line():
    many = [_hit(f"Fix {n}", n < 3, 10 - n) for n in range(7)]
    _html, text = _render_text(_check(new=3, older=12, came_back=many))
    lines = _section(text)
    assert sum(1 for line in lines if "Came back:" in line) == 5
    assert "• And 2 more." in lines


def test_all_holding_says_so_without_inventing_a_zero():
    _html, text = _render_text(_check(new=2, older=0))
    assert _section(text) == ["• 2 fixes from this week still holding in 80 letters."]
    _html, text = _render_text(_check(new=0, older=1))
    assert _section(text) == ["• 1 older fix still holding in 80 letters."]


def test_partial_adds_the_not_every_letter_line():
    _html, text = _render_text(_check(status="partial", checked=30, total=80))
    lines = _section(text)
    assert lines[0].endswith("still holding in 30 letters.")
    assert lines[-1] == "• Not every letter was checked (30 of 80)."


def test_unavailable_never_prints_all_fine():
    for value in ({"status": "unavailable"}, None, "nope", _check(status="unavailable"),
                  _check(checked=0)):
        _html, text = _render_text(value)
        assert _section(text) == ["• We couldn't check whether fixes are holding."]
        assert "still holding" not in text


def test_quotes_are_escaped_in_the_email_html():
    html, _text = _render_text(_check(came_back=[
        _hit("Fix <b>", True, 1, "al", 'He said <script>x</script> & "more"')]))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_build_report_passes_the_check_through_and_fails_soft(monkeypatch):
    data = {"report_date": "2026-09-30", "delivery": {"status": "unavailable"},
            "engagement": {}, "activation": {"status": "unavailable"},
            "finances": {"status": "unavailable"}}
    kwargs = dict(data=data, quality={"status": "unavailable"},
                  decisions={"status": "unavailable"}, trends={"status": "unavailable"},
                  work={"status": "unavailable"})
    _s, _h, text = report.build_business_report(
        object(), fix_check=_check(came_back=[_hit("Passed through", True, 1)]), **kwargs)
    assert "Came back: Passed through." in text
    # No injected result and nothing readable: the section says it could not check.
    _s, _h, text = report.build_business_report(object(), **kwargs)
    assert "We couldn't check whether fixes are holding." in text


def test_send_passes_trends_work_and_fix_check_into_the_frozen_report(temp_db):
    from business_report_data import previous_et_day_bounds
    now = datetime(2026, 10, 1, 9, 30, tzinfo=report.ET)
    day = previous_et_day_bounds(now)[0].astimezone(report.ET).date().isoformat()
    data = {"report_date": day, "delivery": {"status": "unavailable"}, "engagement": {},
            "activation": {"status": "unavailable"}, "finances": {"status": "unavailable"}}
    sent = []
    out = report.send_business_report(
        temp_db, now=now, data=data, quality={"status": "unavailable"},
        decisions={"status": "unavailable"}, trends={"status": "unavailable"},
        work={"status": "unavailable"},
        fix_check=_check(came_back=[_hit("Frozen fix", True, 1)]),
        sender=lambda to, subject, html, **kw: sent.append(kw["text_body"]) or {"id": "p1"},
        recipient="founder@example.com")
    assert out["status"] == "sent"
    assert "Came back: Frozen fix." in sent[0]


def test_send_window_is_930_to_1145_et(temp_db):
    from business_report_data import previous_et_day_bounds

    def attempt(hour, minute):
        now = datetime(2026, 10, 1, hour, minute, tzinfo=report.ET)
        day = previous_et_day_bounds(now)[0].astimezone(report.ET).date().isoformat()
        return report.send_business_report(
            temp_db, now=now, data={"report_date": day}, recipient="founder@example.com",
            sender=lambda *a, **k: pytest.fail("must not send outside the window"))["status"]

    for hour, minute in ((6, 45), (9, 29), (11, 46), (12, 0)):
        assert attempt(hour, minute) == "outside_window"
