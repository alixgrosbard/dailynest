"""The founder's morning note: one plain letter about yesterday's letters.

Alix 2026-10-15: "i dont read any of my DailyNest business report emails"
and "i want it to read like my head engineer or head of product telling me
about the day's digests, what we're working on, what we need to work on".
Then: each problem must turn into an action. Every problem in the note
carries a Show me link: the family's delivered letter (as they read it,
made inert) and the original email behind the row, on a signed page. No
admin key ever rides in the email. (A Fix it button that starts a Claude
Code session is designed but not wired: it needs Alix's explicit go-ahead.)

The facts are the SAME evidence the old sectioned report read
(business_report.gather_report_evidence) plus last night's spot-check flags
and a See-email link count. Code turns them into a list of problems; a model
writes the prose around them. Every number the model writes must appear in
the facts, or that paragraph falls back to a sentence code wrote. If the
model does not answer at all, the whole note is written by code. The note
replaces both the morning business report and the nightly digest check
email; `MORNING_NOTE=0` brings the old report back.

Camp coverage flags ("no camp emails have come through") only count June to
August: in October there is no camp mail to miss.

SUNSET: keep `MORNING_NOTE` as the kill switch until two weeks of notes have
gone out; then delete the old sectioned renderer and the switch together.
"""

from __future__ import annotations

import hashlib
import hmac
import html as _html
import json
import os
import re
from collections import OrderedDict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
NOTE_KEY = "morning_note:%s"
CAMP_MONTHS = (6, 7, 8)
MAX_PROBLEMS = 8
MAX_EXAMPLES = 5
LINK_DAYS = 21                       # how long a note's links keep working
MODEL_MAX_TOKENS = 2500
MODEL_TIMEOUT = 120.0


def enabled() -> bool:
    """Kill switch, unset = ON (the Render env list is full)."""
    return (os.environ.get("MORNING_NOTE") or "").strip().lower() not in (
        "0", "false", "no", "off")


def base_url() -> str:
    return (os.environ.get("BASE_URL") or "https://dailynest.io").rstrip("/")


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _family(email: Any) -> str:
    e = _text(email).lower()
    return e.split("@")[0] if "@" in e else e


def _esc(value: Any) -> str:
    return _html.escape(_text(value), quote=True)


# ---------------------------------------------------------------------------
# Signed links
# ---------------------------------------------------------------------------

def _secret() -> bytes:
    return (os.environ.get("SECRET_KEY") or "dev-secret-key-change-in-prod").encode("utf-8")


def sign(report_date: str, pid: str, action: str, n: int = 0) -> str:
    msg = f"morning-note:{report_date}:{pid}:{action}:{int(n)}".encode("utf-8")
    return hmac.new(_secret(), msg, hashlib.sha256).hexdigest()[:32]


def verify(report_date: str, pid: str, action: str, n: int, token: str) -> bool:
    if not (isinstance(token, str) and re.fullmatch(r"[0-9a-f]{32}", token or "")):
        return False
    try:
        day = date.fromisoformat(report_date)
    except (TypeError, ValueError):
        return False
    today = datetime.now(ET).date()
    if not (today - timedelta(days=LINK_DAYS) <= day <= today):
        return False
    return hmac.compare_digest(sign(report_date, pid, action, n), token)


def link(report_date: str, pid: str, action: str, n: int = 0) -> str:
    t = sign(report_date, pid, action, n)
    if action == "show":
        return f"{base_url()}/note/{report_date}/{pid}?t={t}"
    return f"{base_url()}/note/{report_date}/{pid}/{action}/{int(n)}?t={t}"


# ---------------------------------------------------------------------------
# Yesterday's letters
# ---------------------------------------------------------------------------

def day_bounds_utc(day: date) -> Tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=ET)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def letters_for_day(db, day: date) -> List[Dict[str, Any]]:
    start, end = day_bounds_utc(day)
    fmt = "%Y-%m-%d %H:%M:%S"
    try:
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT h.id, h.user_id, u.email, h.sent_at, h.resend_message_id, "
                "h.digest_content FROM digest_history h LEFT JOIN users u ON u.id = h.user_id "
                "WHERE h.sent_at >= ? AND h.sent_at < ? ORDER BY h.sent_at",
                (start.strftime(fmt), end.strftime(fmt))).fetchall()
    except Exception as exc:  # noqa: BLE001
        print(f"[morning-note] could not read letters: {type(exc).__name__}")
        return []
    keys = ("id", "user_id", "email", "sent_at", "resend_message_id", "html")
    out = []
    for r in rows:
        row = dict(zip(keys, tuple(r)))
        row["email"] = _text(row.get("email")).lower()
        out.append(row)
    return out


_ANCHOR_RE = re.compile(r"<a\b[^>]*>(.*?)</a>", re.S | re.I)
_HREF_RE = re.compile(r"""href\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def _href(tag: str) -> str:
    m = _HREF_RE.search(tag or "")
    return _html.unescape(m.group(2)) if m else ""


def destination(href: str) -> str:
    """Where a letter link really goes. See email is wrapped in /track (a
    signed click logger) with the real address in `next`, URL-encoded."""
    from urllib.parse import parse_qs, urlsplit
    try:
        parts = urlsplit(href or "")
    except ValueError:
        return href or ""
    if parts.path.rstrip("/").endswith("/track"):
        nxt = (parse_qs(parts.query).get("next") or [""])[0]
        return nxt
    return href or ""


def _is_email_page(url: str) -> bool:
    """A See email destination on our own site: opens the email, changes
    nothing."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (host in ("dailynest.io", "www.dailynest.io", "join.dailynest.io")
            and parts.path.startswith("/email/"))


def link_health(letters: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """Count every See email button yesterday by where it leads.

    exact  = opens the one email on dailynest.io (signed item or message link)
    search = only a Gmail search for the subject (we could not prove the email)
    off    = greyed out ("Original email unavailable")
    """
    exact = search = off = 0
    letters_with_off = set()
    for row in letters:
        h = str(row.get("html") or "")
        if not h:
            continue
        for m in _ANCHOR_RE.finditer(h):
            label = re.sub(r"<[^>]+>", "", m.group(1)).strip().lower()
            if label != "see email":
                continue
            dest = destination(_href(m.group(0)))
            if "#search/" in dest:
                search += 1
            elif _is_email_page(dest):
                exact += 1
        n_off = len(re.findall(r'aria-disabled="true"[^>]*>\s*See email\s*<', h))
        off += n_off
        if n_off:
            letters_with_off.add(row.get("email"))
    total = exact + search + off
    return {"total": total, "exact": exact, "search": search, "off": off,
            "letters": len([r for r in letters if r.get("html")]),
            "families_with_off": len(letters_with_off)}


# ---------------------------------------------------------------------------
# Problems
# ---------------------------------------------------------------------------

def _camp_flag(check_id: Any, message: Any) -> bool:
    c = _text(check_id).lower()
    m = _text(message).lower()
    return ("camp" in c or "coverage" in c or "signed up for" in m and "camp" in m
            or "nothing about it has reached a briefing" in m)


def _new_problem(pid, label, source, **extra):
    p = {"id": pid, "label": label, "source": source, "families": 0,
         "week_avg": None, "examples": []}
    p.update(extra)
    return p


def _letter_lookup(letters):
    by_receipt, by_id, by_email = {}, {}, {}
    for row in letters:
        if row.get("resend_message_id"):
            by_receipt[str(row["resend_message_id"])] = row
        by_id[row.get("id")] = row
        by_email.setdefault(row.get("email"), row)       # first letter of the day
        local = _family(row.get("email"))
        by_email.setdefault(local, row)
    return by_receipt, by_id, by_email


def build_problems(ev: Mapping[str, Any], qa_findings: List[Mapping[str, Any]],
                   letters: List[Mapping[str, Any]], day: date) -> List[Dict[str, Any]]:
    """Every problem we can point at, with up to five real examples each.
    Ordered: families affected, most first."""
    import business_report_trends as trends_mod

    by_receipt, by_id, by_email = _letter_lookup(letters)
    trend_by_key = {}
    trends = ev.get("trends") or {}
    if isinstance(trends, Mapping):
        for k in trends.get("kinds") or []:
            trend_by_key[k.get("key")] = k

    problems: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    def add_example(p, email, what, quote="", letter=None, source_id="", mailbox=""):
        families = p.setdefault("_families", set())
        families.add(_text(email).lower())
        if len(p["examples"]) >= MAX_EXAMPLES:
            return
        p["examples"].append({
            "email": _text(email).lower(),
            "what": _text(what)[:400],
            "quote": _text(quote)[:300],
            "digest_history_id": (letter or {}).get("id"),
            "user_id": (letter or {}).get("user_id"),
            "source_id": _text(source_id),
            "mailbox": _text(mailbox),
        })

    # 1. The fact-check: every delivered row against its own email.
    quality = ev.get("quality") or {}
    for f in (quality.get("findings") or []) if isinstance(quality, Mapping) else []:
        cat = _text(f.get("category")).lower()
        key, label = trends_mod.FACT_KINDS.get(cat, (cat or "other", "Other mistake"))
        p = problems.get(key) or problems.setdefault(key, _new_problem(key, label, "fact_check"))
        evidence = f.get("evidence") or {}
        letter = by_receipt.get(_text(f.get("receipt_id"))) or by_email.get(_text(f.get("email")).lower())
        add_example(p, f.get("email"), f.get("summary"), evidence.get("delivered_quote", ""),
                    letter, evidence.get("source_id", ""), evidence.get("source_mailbox_user_id", ""))

    # 2. The letter standard: rules every letter must follow (repeats, junk...).
    try:
        import letter_standard_nightly as lsn
        records = lsn.records_for_day(_db_of(ev), day) if _db_of(ev) is not None else []
    except Exception:  # noqa: BLE001
        records = []
    for rec in records:
        for f in rec.get("findings") or []:
            if not f.get("hard") and f.get("rule") not in ("todo_is_a_task", "short_todo_list"):
                continue
            key, label = trends_mod.STANDARD_KINDS.get(f.get("rule"), (f.get("rule"), f.get("rule")))
            p = problems.get(key) or problems.setdefault(key, _new_problem(key, label, "standard"))
            letter = by_id.get(rec.get("digest_history_id")) or by_email.get(_text(rec.get("email")).lower())
            add_example(p, rec.get("email"), f.get("detail"), "", letter)

    # 3. Fixes we shipped that came back in yesterday's letters.
    fix_check = ev.get("fix_check") or {}
    for i, item in enumerate((fix_check.get("came_back") or []) if isinstance(fix_check, Mapping) else []):
        if not isinstance(item, Mapping):
            continue
        key = f"came_back_{i}"
        p = problems.setdefault(key, _new_problem(
            key, f"A fix that did not hold: {_text(item.get('fix'))}", "fix_check"))
        for ex in item.get("examples") or []:
            fam = _text(ex.get("family")).lower()
            letter = by_email.get(fam)
            add_example(p, (letter or {}).get("email") or fam, "Came back after we fixed it",
                        ex.get("quote", ""), letter)
        p["reported_families"] = int(item.get("families") or 0)

    # 4. Last night's reviewer: things no fixed list covers.
    for i, f in enumerate(qa_findings or []):
        if f.get("bucket") != "novel":
            continue
        if _camp_flag(f.get("check_id"), f.get("message")) and day.month not in CAMP_MONTHS:
            continue
        key = f"new_{i}"
        p = problems.setdefault(key, _new_problem(key, _text(f.get("message"))[:200], "reviewer"))
        email = _text(f.get("user_email")).lower()
        add_example(p, email, f.get("message"), "", by_email.get(email) or by_email.get(_family(email)))

    # 5. The editor's open read of the whole day.
    editor = ev.get("editor") or {}
    for i, c in enumerate((editor.get("concerns") or []) if isinstance(editor, Mapping) else []):
        if str(c.get("severity") or "").lower() == "low":
            continue
        key = f"editor_{i}"
        p = problems.setdefault(key, _new_problem(key, _text(c.get("what"))[:200], "editor"))
        idx = c.get("letter")
        sampled = editor.get("sampled") or []
        fam = sampled[idx - 1] if isinstance(idx, int) and 0 < idx <= len(sampled) else ""
        letter = by_email.get(_text(fam).lower())
        add_example(p, (letter or {}).get("email") or fam, c.get("what"), c.get("evidence", ""), letter)

    # 6. A letter that did not arrive: the delivery rows already name the
    # family; the note used to say only "1 failed".
    try:
        for row in ((ev.get("data") or {}).get("delivery") or {}).get("rows") or []:
            status = _text(row.get("delivery_status")).lower()
            if status not in ("bounced", "suppressed", "failed"):
                continue
            email = _text(row.get("email")).lower()
            p = problems.get("not_delivered") or problems.setdefault(
                "not_delivered", _new_problem(
                    "not_delivered", "A family's letter did not arrive", "delivery"))
            letter = by_id.get(row.get("id")) or by_email.get(email)
            add_example(p, email, f"The letter {status} and did not reach {_family(email)}.",
                        "", letter)
    except Exception as exc:  # noqa: BLE001
        print(f"[morning-note] delivery problems skipped: {type(exc).__name__}")

    # 7. The second pass that reads the day's emails again for items the
    # letter left out. Another module owns the lookup; any failure leaves the
    # note exactly as it was.
    if "_second_pass" in ev:             # compose() already asked once
        missed = ev.get("_second_pass")
    else:
        try:
            import missed_item_check as _missed
            missed = _missed.note_examples(_db_of(ev), day) if _db_of(ev) is not None else None
        except Exception:  # noqa: BLE001
            missed = None
    try:
        items = (missed or {}).get("items") or []
        if items:
            none_added = not any(i.get("added") for i in items)
            label = ("Possibly left out of the letter (second pass, watching only)"
                     if none_added else "Items the second pass found missing")
            p = problems.setdefault("possibly_missed",
                                    _new_problem("possibly_missed", label, "second_pass"))
            for i in items:
                email = _text(i.get("email")).lower()
                what = (f"\"{_text(i.get('title'))}\" on {_text(i.get('date'))} is in the "
                        f"email \"{_text(i.get('subject'))}\" but was not in the letter.")
                if i.get("added"):
                    what += " It was added before sending."
                add_example(p, email, what, i.get("quote", ""),
                            by_email.get(email) or by_email.get(_family(email)),
                            i.get("gmail_id", ""), i.get("user_id", ""))
    except Exception as exc:  # noqa: BLE001
        print(f"[morning-note] second-pass problems skipped: {type(exc).__name__}")

    out = []
    for p in problems.values():
        fams = p.pop("_families", set())
        p["families"] = max(len(fams), int(p.pop("reported_families", 0) or 0))
        t = trend_by_key.get(p["id"])
        if t is not None:
            p["week_avg"] = t.get("week_avg")
        out.append(p)
    # Undelivered and left-out letters mean a parent may have missed
    # something, so they always lead.
    first = {"not_delivered": 0, "possibly_missed": 1}
    out.sort(key=lambda p: (first.get(p["id"], 2), -p["families"], p["source"] != "fact_check"))
    return out


def _db_of(ev):
    return ev.get("_db")


# ---------------------------------------------------------------------------
# The facts the writer sees
# ---------------------------------------------------------------------------

def _trend_words(now: int, before: Any) -> str:
    if before is None:
        return "no earlier days to compare"
    b = round(float(before))
    if now > b:
        return f"up from about {b} a day last week"
    if now < b:
        return f"down from about {b} a day last week"
    return f"about the same as last week ({b} a day)"


def facts(ev: Mapping[str, Any], problems: List[Mapping[str, Any]], links: Mapping[str, Any],
          never_received: List[str], report_date: str) -> Dict[str, Any]:
    import business_report as br
    data = ev.get("data") or {}
    delivery = data.get("delivery") or {}
    trends = ev.get("trends") or {}
    fixed, nxt = br._work_lines(ev.get("work"), ev.get("repair"))
    decisions = br._decision_lines(ev.get("decisions"))
    business = br._business_lines(data.get("engagement") or {}, data.get("activation") or {},
                                  data.get("finances") or {})
    standard = ev.get("standard") or {}
    not_delivered = []
    for row in (delivery.get("rows") or []):
        if _text(row.get("delivery_status")).lower() in ("bounced", "suppressed", "failed"):
            fam = _family(row.get("email"))
            if fam and fam not in not_delivered:
                not_delivered.append(fam)
    out = {
        "day": report_date,
        "letters": {
            "delivered": delivery.get("delivered"),
            "sent": delivery.get("submitted"),
            "failed": delivery.get("failed"),
            "families_checked": trends.get("checked") if isinstance(trends, Mapping) else None,
            "families_with_a_mistake": trends.get("with_mistake") if isinstance(trends, Mapping) else None,
            "families_with_a_mistake_week_avg": (trends.get("week_avg_with_mistake")
                                                 if isinstance(trends, Mapping) else None),
            "letters_meeting_every_rule": standard.get("passing") if isinstance(standard, Mapping) else None,
            "letters_graded_on_rules": standard.get("graded") if isinstance(standard, Mapping) else None,
            "not_delivered_to": not_delivered,
        },
        "see_email_buttons": dict(links),
        "families_who_never_got_a_letter": list(never_received or [])[:10],
        "problems": [{
            "id": p["id"], "what": p["label"], "families_yesterday": p["families"],
            "trend": _trend_words(p["families"], p.get("week_avg")),
            "examples": [{"family": _family(x["email"]), "what": x["what"], "quote": x["quote"]}
                         for x in p["examples"][:3]],
        } for p in problems[:MAX_PROBLEMS]],
        "shipped_this_week": fixed,
        "being_worked_on": nxt,
        "waiting_on_alix": decisions,
        "business": business,
        "editor_headline": _text((ev.get("editor") or {}).get("headline")),
    }
    missed = ev.get("_second_pass")
    if isinstance(missed, Mapping):
        out["second_pass_before_sending"] = {
            "letters_checked": missed.get("checked"),
            "could_not_check": missed.get("could_not_check"),
            "possible_missed_items": len(missed.get("items") or []),
        }
    quiet = ev.get("_quiet_inboxes")
    if isinstance(quiet, Mapping) and quiet.get("status") == "complete":
        out["connected_inboxes_gone_quiet"] = list(quiet.get("quiet_inboxes") or [])
    return out


WRITER_SYSTEM = (
    "You are DailyNest's head of product writing the founder's morning note about "
    "yesterday's letters to parents. DailyNest reads parents' school email and sends "
    "each family one daily letter. The founder is not an engineer. Write like a sharp, "
    "honest colleague: plain words a five-year-old could follow, short sentences, "
    "contractions, no jargon, no code words, no em dashes, no bullet lists, never "
    "'everything looks great' unless the facts say so.")


def writer_prompt(f: Mapping[str, Any]) -> str:
    return "\n".join([
        "FACTS (the only things you may say; every number you write must appear here):",
        json.dumps(f, indent=1, default=str),
        "",
        "Write the note. Return JSON only:",
        '{"subject": "<under 70 characters: the single most important thing about yesterday>",',
        ' "opening": "<2-3 sentences: did every family get a letter, how good were they overall, '
        'better or worse than last week>",',
        ' "problems": [{"id": "<a problem id from FACTS>", "text": "<2-3 sentences: what went '
        'wrong in plain words, how many families, getting better or worse, one concrete example '
        'with the family name>"}],',
        ' "working_on": "<1-2 sentences from shipped_this_week and being_worked_on>",',
        ' "needs_work": "<1-2 sentences: the most important thing we are NOT working on yet and '
        'should be, judged from the problems>",',
        ' "decision": "<one sentence on what is waiting on Alix, or \'Nothing needs you today.\'>",',
        ' "business": "<1-2 sentences on opens, signups and money>"}',
        "",
        "Rules: pick at most 6 problems, most important first (a wrong date, a broken See email "
        "button or a family missing a letter matters more than wording). Merge problems that are "
        "the same thing. Skip anything trivial. If the See email numbers show buttons that only "
        "search Gmail or are greyed out, say how many. Use family names exactly as given. Do not "
        "invent numbers, families or examples.",
    ])


def _default_writer(prompt: str) -> Optional[str]:
    try:
        import llm_client
        import oneshot_digest
        client = llm_client.make_check_client(timeout=MODEL_TIMEOUT, max_retries=0)
        model = oneshot_digest.deep_review_model() or oneshot_digest.check_model_name()
        resp = client.messages.create(
            model=model, max_tokens=MODEL_MAX_TOKENS, temperature=0, system=WRITER_SYSTEM,
            messages=[{"role": "user", "content": prompt}])
        return llm_client.response_text(resp) or ""
    except Exception as exc:  # noqa: BLE001
        print(f"[morning-note] writer unavailable: {type(exc).__name__}: {exc}")
        return None


def _parse(reply: Optional[str]) -> Optional[Dict[str, Any]]:
    if not reply:
        return None
    text = str(reply).strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        value = json.loads(text[a:b + 1])
    except Exception:  # noqa: BLE001
        return None
    return value if isinstance(value, dict) else None


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _numbers_in(value: Any) -> set:
    return set(_NUM_RE.findall(json.dumps(value, default=str)))


def numbers_ok(text: str, allowed: set) -> bool:
    """Every number in the prose is a number in the facts it describes."""
    return all(n in allowed for n in _NUM_RE.findall(text or ""))


def _clean(text: Any) -> str:
    return _text(text).replace("—", ", ").replace("–", "-")


# ---------------------------------------------------------------------------
# Code-written fallbacks
# ---------------------------------------------------------------------------

def fallback_problem_text(p: Mapping[str, Any]) -> str:
    n = p.get("families") or 0
    fam = "family" if n == 1 else "families"
    s = f"{p['label']}: {n} {fam} yesterday, {_trend_words(n, p.get('week_avg'))}."
    ex = (p.get("examples") or [None])[0]
    if ex and ex.get("what") and ex.get("what") != p["label"]:
        s += f" For example, {_family(ex['email'])}: {ex['what']}"
        if not s.endswith("."):
            s += "."
    return s


def fallback_opening(f: Mapping[str, Any]) -> str:
    L = f["letters"]
    parts = []
    if L.get("delivered") is not None and L.get("sent"):
        parts.append(f"{L['delivered']} of {L['sent']} letters were delivered yesterday.")
    elif L.get("delivered") is not None:
        parts.append(f"{L['delivered']} letters were delivered yesterday.")
    if L.get("families_with_a_mistake") is not None and L.get("families_checked"):
        parts.append(f"{L['families_with_a_mistake']} of {L['families_checked']} families had a "
                     f"mistake a parent would notice.")
    for fam in (L.get("not_delivered_to") or [])[:3]:
        parts.append(f"{fam}'s letter did not arrive.")
    b = f["see_email_buttons"]
    if b.get("total"):
        parts.append(f"Of {b['total']} See email buttons, {b['exact']} opened the exact email, "
                     f"{b['search']} only searched Gmail and {b['off']} were greyed out.")
    return " ".join(parts) or "We couldn't count yesterday's letters."


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def spot_check_run_dates(report_date: str) -> List[str]:
    """The evening spot-check of the report day is labelled with its UTC
    date: the report day while it runs before 8pm ET, the day after once it
    moves into the 02:00-08:00 UTC quiet window. Both ran before the 9:30am
    note; the later label wins when it has data."""
    d = date.fromisoformat(report_date)
    return [(d + timedelta(days=1)).isoformat(), d.isoformat()]


def _spot_check(db, report_date: str):
    """(flags, families who never got a letter) from the run for this day."""
    import app_state
    for run in spot_check_run_dates(report_date):
        try:
            flags = db.get_qa_findings(run) or []
        except Exception:  # noqa: BLE001
            flags = []
        try:
            never = app_state.get_json("qa:never_received:%s" % run)
        except Exception:  # noqa: BLE001
            never = None
        if flags or never is not None:
            return flags, [str(x) for x in (never or [])][:10]
    return [], []


def compose(ev: Mapping[str, Any], db, report_date: str, writer=None) -> Dict[str, Any]:
    """Facts in, the stored note out (problems, prose, subject). Never raises
    past a code-written note."""
    day = date.fromisoformat(report_date)
    letters = letters_for_day(db, day)
    qa, never = _spot_check(db, report_date)
    ev = dict(ev)
    ev["_db"] = db
    # Small extras for the facts, computed here so facts() keeps its
    # signature. Either lookup failing leaves the note as it was.
    try:
        import missed_item_check as _missed
        sp = _missed.note_examples(db, day)
        ev["_second_pass"] = sp if isinstance(sp, Mapping) else None
    except Exception:  # noqa: BLE001
        ev["_second_pass"] = None
    try:
        import safety_net_alarms
        ev["_quiet_inboxes"] = safety_net_alarms.report_lines(db, day)
    except Exception:  # noqa: BLE001
        pass
    problems = build_problems(ev, qa, letters, day)
    links = link_health(letters)
    f = facts(ev, problems, links, never, report_date)
    allowed = _numbers_in(f)
    reply = (writer or _default_writer)(writer_prompt(f))
    parsed = _parse(reply)
    by_id = {p["id"]: p for p in problems}
    note = {"report_date": report_date, "written_by": "model" if parsed else "code",
            "problems": [], "facts": f}
    if parsed:
        opening = _clean(parsed.get("opening"))
        day_numbers = _numbers_in([f["letters"], f["see_email_buttons"]])
        note["opening"] = (opening if opening and numbers_ok(opening, day_numbers)
                           else fallback_opening(f))
        chosen = []
        for item in parsed.get("problems") or []:
            if not isinstance(item, Mapping):
                continue
            p = by_id.get(_text(item.get("id")))
            if not p or p["id"] in [c["id"] for c in chosen]:
                continue
            text = _clean(item.get("text"))
            own = next((x for x in f["problems"] if x["id"] == p["id"]), {})
            if not text or not numbers_ok(text, _numbers_in(own)):
                text = fallback_problem_text(p)
            chosen.append({**p, "text": text})
            if len(chosen) >= 6:
                break
        if not chosen:
            chosen = [{**p, "text": fallback_problem_text(p)} for p in problems[:6]]
        note["problems"] = chosen
        for k in ("working_on", "needs_work", "decision", "business"):
            v = _clean(parsed.get(k))
            note[k] = v if v and numbers_ok(v, allowed) else ""
        subj = _clean(parsed.get("subject"))
        note["subject"] = subj if subj and numbers_ok(subj, allowed) else ""
    else:
        note["opening"] = fallback_opening(f)
        note["problems"] = [{**p, "text": fallback_problem_text(p)} for p in problems[:6]]
    if not note.get("working_on"):
        note["working_on"] = " ".join(f["being_worked_on"][:3])
    if not note.get("decision"):
        note["decision"] = " ".join(f["waiting_on_alix"][:2]) or "Nothing needs you today."
    if not note.get("business"):
        note["business"] = " ".join(f["business"])
    if f["families_who_never_got_a_letter"]:
        note["never_received"] = f["families_who_never_got_a_letter"]
    label = day.strftime("%a %b %-d")
    head = note.get("subject") or (note["problems"][0]["label"] if note["problems"] else "Yesterday's letters")
    note["subject"] = f"DailyNest, {label}: {head}"[:120]
    return note


def render(note: Mapping[str, Any]) -> Tuple[str, str, str]:
    d = note["report_date"]
    para = ('<p style="margin:0 0 14px;">%s</p>')
    small = ('<p style="margin:-8px 0 16px;font-size:13px;">'
             '<a href="%s" style="color:#4A7AE5;font-weight:700;">Show me</a></p>')
    h = ['<html lang="en"><body style="margin:0;background:#FDF8F3;">'
         '<div style="max-width:620px;margin:0 auto;padding:22px 16px;'
         'font-family:Nunito,Arial,Helvetica,sans-serif;color:#1A1A1F;font-size:16px;line-height:1.55;">']
    t = []
    h.append(para % _esc(note.get("opening")))
    t.append(_text(note.get("opening")))
    if note.get("problems"):
        h.append('<p style="margin:18px 0 10px;font-weight:800;">What went wrong</p>')
        t.append("\nWhat went wrong")
    for p in note.get("problems") or []:
        h.append(para % _esc(p["text"]))
        h.append(small % _esc(link(d, p["id"], "show")))
        t.append(f"{_text(p['text'])}\n  Show me: {link(d, p['id'], 'show')}")
    if note.get("never_received"):
        line = ("These families signed up but have never gotten a letter: "
                + ", ".join(_family(x) for x in note["never_received"]) + ".")
        h.append(para % _esc(line))
        t.append(line)
    for title, key in (("What we're working on", "working_on"),
                       ("What we should work on next", "needs_work"),
                       ("Waiting on you", "decision"), ("The business", "business")):
        if note.get(key):
            h.append(f'<p style="margin:18px 0 6px;font-weight:800;">{_esc(title)}</p>')
            h.append(para % _esc(note[key]))
            t.append(f"\n{title}\n{_text(note[key])}")
    if note.get("renewal_lines"):
        h.append('<p style="margin:18px 0 6px;font-weight:800;">Gmail renewal emails</p>')
        t.append("\nGmail renewal emails")
        for line in note["renewal_lines"]:
            h.append(para % _esc(line))
            t.append(_text(line))
    h.append('<p style="margin:22px 0 0;font-size:12px;color:#777;">Show me opens the family\'s '
             'letter and the email behind it.</p></div></body></html>')
    return note["subject"], "".join(h), "\n\n".join(t)


def build_morning_note(db, notion_client=None, now=None, writer=None, **evidence) -> Tuple[str, str, str]:
    """(subject, html, text). Raises only when even the evidence can't be read,
    so the caller can fall back to the old report."""
    import business_report as br
    ev = br.gather_report_evidence(db, notion_client=notion_client, now=now, **evidence)
    report_date = _text((ev.get("data") or {}).get("report_date"))[:10]
    note = None
    try:
        import app_state
        cached = app_state.get_json(NOTE_KEY % report_date)
        if isinstance(cached, dict) and cached.get("report_date") == report_date:
            note = cached
    except Exception:  # noqa: BLE001
        note = None
    if note is None:
        note = compose(ev, db, report_date, writer=writer)
        try:
            import app_state
            # Two overlapping builds: the first saved note wins, so the one
            # the ledger sends and the one its links read are the same.
            if not app_state.claim(NOTE_KEY % report_date + ":owner", "1"):
                saved = app_state.get_json(NOTE_KEY % report_date)
                if isinstance(saved, dict):
                    note = saved
                else:
                    app_state.set_json(NOTE_KEY % report_date, note)
            else:
                app_state.set_json(NOTE_KEY % report_date, note)
        except Exception as exc:  # noqa: BLE001
            # Links in an unsaved note would lead nowhere: say so in the log;
            # the note still goes out.
            print(f"[morning-note] could not save the note: {type(exc).__name__}")
    # The saved editorial prose may predate a renewal or send-status change.
    # Keep this operational roster deterministic and fresh even for cached notes;
    # the model never decides whether to show a family or rewrites send status.
    note = dict(note)
    note["renewal_lines"] = (br._renewal_yesterday_lines(ev.get("renewal_yesterday"))
                             + br._renewal_lines(ev.get("renewal_plan"))
                             + br._renewal_risk_lines(ev.get("renewal_risk")))
    print(f"[morning-note] built {report_date} written_by={note.get('written_by')} "
          f"problems={len(note.get('problems') or [])}")
    return render(note)


def load_note(report_date: str) -> Optional[Dict[str, Any]]:
    try:
        import app_state
        note = app_state.get_json(NOTE_KEY % report_date)
        return note if isinstance(note, dict) else None
    except Exception:  # noqa: BLE001
        return None


def find_problem(report_date: str, pid: str) -> Optional[Dict[str, Any]]:
    note = load_note(report_date)
    for p in (note or {}).get("problems") or []:
        if p.get("id") == pid:
            return p
    return None


# ---------------------------------------------------------------------------
# Show me
# ---------------------------------------------------------------------------

_PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
         '<meta name="viewport" content="width=device-width,initial-scale=1">'
         '<meta name="robots" content="noindex"><title>%s</title></head>'
         '<body style="margin:0;background:#FDF8F3;font-family:Nunito,Arial,sans-serif;'
         'color:#1A1A1F;"><div style="max-width:760px;margin:0 auto;padding:20px 16px;">%s'
         '</div></body></html>')


def page(title: str, body: str) -> str:
    return _PAGE % (_esc(title), body)


def show_page(report_date: str, pid: str) -> Optional[str]:
    p = find_problem(report_date, pid)
    if not p:
        return None
    parts = [f'<h1 style="font-family:Georgia,serif;font-size:22px;">{_esc(p.get("label"))}</h1>',
             f'<p>{_esc(p.get("text"))}</p>']
    for n, ex in enumerate(p.get("examples") or []):
        parts.append('<div style="background:#fff;border:1px solid #E4DCD0;border-radius:12px;'
                     'padding:14px;margin:12px 0;">')
        parts.append(f'<p style="margin:0 0 6px;font-weight:800;">{_esc(_family(ex.get("email")))}</p>')
        if ex.get("what"):
            parts.append(f'<p style="margin:0 0 6px;">{_esc(ex["what"])}</p>')
        if ex.get("quote"):
            parts.append(f'<p style="margin:0 0 6px;border-left:3px solid #E8726A;padding-left:10px;'
                         f'font-style:italic;">&ldquo;{_esc(ex["quote"])}&rdquo;</p>')
        btns = []
        if ex.get("digest_history_id"):
            btns.append(f'<a href="{_esc(link(report_date, pid, "letter", n))}">See the letter they got</a>')
        if ex.get("source_id") and ex.get("mailbox"):
            btns.append(f'<a href="{_esc(link(report_date, pid, "email", n))}">See the original email</a>')
        if btns:
            parts.append('<p style="margin:6px 0 0;">' + " &nbsp;&middot;&nbsp; ".join(btns) + "</p>")
        parts.append("</div>")
    return page(p.get("label") or "Problem", "".join(parts))


def safe_letter_html(stored_html: str) -> str:
    """The letter as the family read it, made inert: no images (open
    tracking), no buttons that act for the family. See email links stay,
    because they open the original email and change nothing."""
    try:
        import letter_fit
        h = letter_fit.mailed_html(stored_html or "")
    except Exception:  # noqa: BLE001
        h = stored_html or ""
    h = re.sub(r"<img\b[^>]*>", "", h, flags=re.I)
    h = re.sub(r"<script\b.*?</script>", "", h, flags=re.I | re.S)

    def fix_anchor(m):
        tag = m.group(0)
        dest = destination(_href(tag))
        bare = _HREF_RE.sub("", tag)
        if _is_email_page(dest):
            # The bare address, never the /track wrapper: a click here
            # must not count as the family's click.
            return bare[:-1].rstrip() + f' href="{_html.escape(dest, quote=True)}">'
        return bare
    return re.sub(r"<a\b[^>]*>", fix_anchor, h, flags=re.I)


def letter_page(db, report_date: str, pid: str, n: int) -> Optional[str]:
    p = find_problem(report_date, pid)
    ex = ((p or {}).get("examples") or [])
    if not p or not (0 <= n < len(ex)) or not ex[n].get("digest_history_id"):
        return None
    hid = ex[n]["digest_history_id"]
    try:
        with db._connection() as conn:
            row = conn.execute("SELECT digest_content FROM digest_history WHERE id = ?",
                               (hid,)).fetchone()
    except Exception:  # noqa: BLE001
        row = None
    if not row or not row[0]:
        return page("Letter", "<p>That letter is no longer stored.</p>")
    banner = (f'<p style="background:#FFF4D6;padding:10px;border-radius:8px;">'
              f'{_esc(_family(ex[n].get("email")))}\'s letter. Buttons are switched off here, '
              f'except See email.' + (f' Look for: &ldquo;{_esc(ex[n]["quote"])}&rdquo;' if ex[n].get("quote") else "")
              + "</p>")
    return banner + safe_letter_html(row[0])


def email_example(report_date: str, pid: str, n: int) -> Optional[Dict[str, Any]]:
    p = find_problem(report_date, pid)
    ex = ((p or {}).get("examples") or [])
    if not p or not (0 <= n < len(ex)) or not (ex[n].get("source_id") and ex[n].get("mailbox")):
        return None
    return ex[n]


def email_page(payload: Mapping[str, Any], ex: Mapping[str, Any]) -> str:
    if payload.get("error"):
        return page("Email", f"<p>We couldn't open that email ({_esc(payload['error'])}).</p>")
    body = _html.escape(str(payload.get("body") or ""))
    parts = [f'<p style="color:#555;">The email behind {_esc(_family(ex.get("email")))}\'s row.</p>',
             f'<h1 style="font-size:20px;">{_esc(payload.get("subject"))}</h1>',
             f'<p style="color:#555;">From {_esc(payload.get("from"))} &middot; {_esc(payload.get("internal_date"))}</p>',
             f'<pre style="white-space:pre-wrap;font-family:inherit;background:#fff;border:1px solid #E4DCD0;'
             f'border-radius:12px;padding:14px;">{body}</pre>']
    return page(payload.get("subject") or "Email", "".join(parts))


__all__ = ["enabled", "build_morning_note", "compose", "render", "show_page", "letter_page",
           "email_example", "email_page", "verify", "link_health", "build_problems"]
