"""Fail-closed validation for email source controls in rendered digests.

This module deliberately validates the bytes that are about to be persisted or
sent.  It does not repair links, search a mailbox, or infer provenance.
It can DISABLE a control it cannot prove (see `neutralize_source_controls`),
which is the opposite of repair: no new link is ever invented here.
"""

from collections import Counter
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit
import os
import re


_LABEL_RE = re.compile(
    r"(?:\bsee(?:\s+the)?(?:\s+teacher(?:['’]s)?)?\s+email\b"
    r"|\b(?:open|view|read)\s+(?:the\s+)?(?:original\s+)?email\b"
    r"|\b(?:open|view|read)\s+in\s+gmail\b"
    r"|\bsearch\s+in\s+gmail\b"
    r"|\bteacher(?:['’]s)?\s+email\b)", re.I)
_HEX_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$", re.I)
_SAFE_MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


class SourceControlViolation(ValueError):
    """A rendered source-email control cannot be safely delivered."""

    def __init__(self, violations, diagnostics=None):
        self.violations = list(violations or [])
        self.diagnostics = list(diagnostics or [])
        counts = Counter(v.get("code", "invalid") for v in self.violations)
        self.reason = ", ".join(
            f"{code}({count})" for code, count in sorted(counts.items()))
        super().__init__(f"source controls invalid: {self.reason or 'unknown'}")


class _AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.leaf_controls = []
        self._stack = []
        self._elements = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        keys = [str(k).lower() for k, _ in attrs]
        attributes = {str(k).lower(): str(v or "") for k, v in attrs}
        if len(keys) != len(set(keys)) and "href" in keys:
            attributes["_duplicate_href"] = "1"
        if tag == "a":
            self._stack.append({"attrs": attributes, "text": []})
        if self._elements:
            self._elements[-1]["children"] += 1
        self._elements.append({
            "tag": tag, "attrs": attributes, "text": [],
            "direct": [], "children": 0,
            "under_anchor": any(e["tag"] == "a" for e in self._elements),
        })
        # HTML email contains many void elements without an explicit slash.
        # They cannot become parents of later controls.
        if tag in _VOID_TAGS:
            self._elements.pop()

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        keys = [str(k).lower() for k, _ in attrs]
        attributes = {str(k).lower(): str(v or "") for k, v in attrs}
        if len(keys) != len(set(keys)) and "href" in keys:
            attributes["_duplicate_href"] = "1"
        if tag == "a":
            self.anchors.append({"attrs": attributes, "text": ""})

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "a" and self._stack:
            anchor = self._stack.pop()
            self.anchors.append({
                "attrs": anchor["attrs"],
                "text": "".join(anchor["text"]),
            })
        for position in range(len(self._elements) - 1, -1, -1):
            if self._elements[position]["tag"] != tag:
                continue
            # Close any unterminated descendants before the matching element;
            # otherwise a missing </span> can swallow all following siblings.
            while len(self._elements) > position:
                self._record_leaf(self._elements.pop())
            break

    def _record_leaf(self, node):
        tag = node["tag"]
        if (tag not in ("span", "button")
                or node["under_anchor"]
                or _normalize_text("".join(node["text"])) != "see email"):
            return
        parent = self._elements[-1] if self._elements else None
        # Surrounding prose is identified by direct text on the parent. Other
        # void/formatting children do not make an exact leaf label prose.
        standalone = parent is None or not "".join(parent["direct"]).strip()
        explicitly_disabled = (
            str(node["attrs"].get("aria-disabled") or "").lower() == "true"
            or _normalize_text(node["attrs"].get("title"))
            == "original email unavailable")
        if standalone or explicitly_disabled:
            self.leaf_controls.append({"tag": tag})

    def handle_data(self, data):
        if self._stack:
            self._stack[-1]["text"].append(data)
        for element in self._elements:
            element["text"].append(data)
        if self._elements:
            self._elements[-1]["direct"].append(data)

    def finish(self):
        # HTMLParser intentionally tolerates a missing closing tag. Treat an
        # unterminated anchor as a real control so it cannot bypass the gate.
        while self._stack:
            anchor = self._stack.pop()
            self.anchors.append({
                "attrs": anchor["attrs"],
                "text": "".join(anchor["text"]),
            })
        while self._elements:
            self._record_leaf(self._elements.pop())
        return self.anchors


def _normalize_text(value):
    return " ".join(str(value or "").replace("\xa0", " ").split()).casefold()


def _label(anchor):
    attrs = anchor.get("attrs") or {}
    values = [anchor.get("text") or ""]
    for key in ("aria-label", "title", "data-label"):
        if attrs.get(key):
            values.append(attrs[key])
    return " ".join(" ".join(values).replace("\xa0", " ").split())


def _is_email_control(anchor):
    label = _label(anchor)
    return bool(_LABEL_RE.search(label))


def _violation(code, index):
    # Never include hrefs, query strings, tokens, or customer text. The index
    # is only the bounded location of the offending control in the HTML.
    return {"code": code, "anchor": int(index)}


def _allowed_host(hostname, base_url):
    host = (hostname or "").lower().rstrip(".")
    expected = (urlsplit(base_url).hostname or "dailynest.io").lower().rstrip(".")
    known = {"dailynest.io", "www.dailynest.io", "join.dailynest.io"}
    return bool(host and (host == expected or
                          (expected in known and host in known)))


def _parse_query(parsed):
    try:
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except (TypeError, ValueError):
        return None
    if any(len(values) != 1 for values in query.values()):
        return None
    return {key: values[0] for key, values in query.items()}


def _check_owner_mailbox(db, owner_id, mailbox_id):
    from source_email_links import authorized_mailbox
    if not owner_id or not db:
        raise LookupError("mailbox lookup unavailable")
    try:
        return bool(authorized_mailbox(db, owner_id, mailbox_id))
    except Exception:
        raise LookupError("mailbox lookup failed")


def _check_item(db, owner_id, kind, item_id, source):
    from source_email_links import owned_source_row
    if not owner_id or not db:
        raise LookupError("item lookup unavailable")
    try:
        row = owned_source_row(db, owner_id, kind, item_id)
    except Exception:
        raise LookupError("item lookup failed")
    if not row:
        return False
    current_source = str(row.get("source_email_id") or "").strip()
    if current_source.startswith("fwd-"):
        return _check_forwarded_source(db, owner_id, current_source)
    from source_email_links import native_gmail_id
    if (not current_source or current_source.startswith("sms-")
            or current_source.startswith("upload-")
            or not native_gmail_id(current_source)):
        return False
    mailbox_id = str(row.get("source_mailbox_user_id") or "").strip()
    if not mailbox_id or not _check_owner_mailbox(db, owner_id, mailbox_id):
        return False
    # The capability HMAC binds the source ID that was rendered. A later
    # authorized retro repair can legitimately change the row's current
    # source, so the final delivery contract checks current ownership and
    # mailbox authorization without rejecting an older signed item URL.
    return True


def _check_forwarded_source(db, owner_id, source_id):
    """Verify a retained forward through its current owner-bound record."""
    if not owner_id or not db or not str(source_id or "").startswith("fwd-"):
        raise LookupError("forwarded source lookup unavailable")
    getter = getattr(db, "get_submitted_source", None)
    if getter is None:
        raise LookupError("forwarded source lookup unavailable")
    try:
        source = getter(owner_id, source_id)
    except Exception:
        raise LookupError("forwarded source lookup failed")
    return bool(isinstance(source, dict)
                and source.get("user_id") == owner_id
                and source.get("source_id") == source_id
                and source.get("source_kind") == "forwarded_email")


def _safe_gmail_search(parsed):
    """Accept only Gmail's fixed mailbox-search destination, never a message URL."""
    if ((parsed.hostname or "").lower().rstrip(".") != "mail.google.com"
            or parsed.scheme != "https" or parsed.path != "/mail/u/0/"
            or parsed.query or not parsed.fragment.startswith("search/")):
        return False
    query = unquote(parsed.fragment[len("search/"):])
    return bool(query and len(query) <= 1000
                and not any(ord(char) < 32 for char in query))


def _validate_viewer_url(raw_href, index, *, owner_id, db, base_url,
                         _depth=0):
    if _depth > 1:
        return [_violation("nested_viewer_too_deep", index)]
    href = str(raw_href or "").strip()
    if not href or href in ("#", "/#") or href.lower().startswith(
            ("javascript:", "mailto:", "data:")):
        return [_violation("missing_or_inert_destination", index)]
    if len(href) > 12000:
        return [_violation("destination_too_long", index)]
    try:
        parsed = urlsplit(href)
    except ValueError:
        return [_violation("malformed_viewer_url", index)]
    try:
        if parsed.port not in (None, 443) or parsed.username or parsed.password:
            return [_violation("malformed_viewer_url", index)]
    except ValueError:
        return [_violation("malformed_viewer_url", index)]
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "mail.google.com" or host == "gmail.com" or host.endswith(".gmail.com"):
        return ([] if _safe_gmail_search(parsed)
                else [_violation("raw_gmail_destination", index)])
    if parsed.scheme != "https" or not _allowed_host(host, base_url):
        return [_violation("non_dailynest_viewer", index)]
    query = _parse_query(parsed)
    if query is None:
        return [_violation("malformed_viewer_url", index)]
    path = unquote(parsed.path or "")

    # Tracked See email controls must carry a signed track capability and a
    # nested DailyNest viewer URL. +Calendar and other tracked affordances are
    # not email controls and never reach this function.
    if path.rstrip("/") == "/track":
        from digest_sender import verify_track_token
        if query.get("aff") != "see_email":
            return [_violation("wrong_track_affordance", index)]
        if not all(query.get(k) for k in ("u", "kind", "id", "t", "next")):
            return [_violation("malformed_track_viewer", index)]
        if owner_id and query.get("u") != owner_id:
            return [_violation("track_owner_mismatch", index)]
        if not verify_track_token(query["u"], query["kind"], query["id"],
                                  query["aff"], query["t"]):
            return [_violation("invalid_track_signature", index)]
        return _validate_viewer_url(
            query["next"], index, owner_id=owner_id, db=db,
            base_url=base_url, _depth=_depth + 1)

    if path.rstrip("/") == "/find-email":
        from source_email_links import verify_email_find_token
        if not set(query) <= {"u", "q", "t", "m"} or not all(
                query.get(k) for k in ("u", "q", "t")):
            return [_violation("malformed_find_viewer", index)]
        mailbox = query.get("m") or query["u"]
        if not verify_email_find_token(query["u"], mailbox, query["q"], query["t"]):
            return [_violation("invalid_find_signature", index)]
        if owner_id:
            if query["u"] != owner_id:
                return [_violation("find_owner_mismatch", index)]
            try:
                if not _check_owner_mailbox(db, owner_id, mailbox):
                    return [_violation("owner_mailbox_not_authorized", index)]
            except LookupError:
                return [_violation("owner_mailbox_lookup_failed", index)]
        return []

    parts = [part for part in path.split("/") if part]
    if len(parts) == 2 and parts[0] == "email":
        from digest_sender import verify_email_token
        from source_email_links import native_gmail_id
        message_id = parts[1]
        is_forwarded = message_id.startswith("fwd-")
        if (not _SAFE_MESSAGE_ID_RE.fullmatch(message_id)
                or (not native_gmail_id(message_id) and not is_forwarded)):
            return [_violation("malformed_message_viewer", index)]
        if set(query) != {"u", "t"} or not query.get("u") or not query.get("t"):
            return [_violation("malformed_message_viewer", index)]
        if not verify_email_token(query["u"], message_id, query["t"]):
            return [_violation("invalid_message_signature", index)]
        if message_id.startswith("fwd-") and owner_id:
            if query["u"] != owner_id:
                return [_violation("forwarded_source_owner_mismatch", index)]
            try:
                if not _check_forwarded_source(db, owner_id, message_id):
                    return [_violation("forwarded_source_not_owned", index)]
            except LookupError:
                return [_violation("forwarded_source_lookup_failed", index)]
            return []
        if owner_id:
            try:
                if not _check_owner_mailbox(db, owner_id, query["u"]):
                    return [_violation("owner_mailbox_not_authorized", index)]
            except LookupError:
                return [_violation("owner_mailbox_lookup_failed", index)]
        return []

    if len(parts) == 4 and parts[:2] == ["email", "item"]:
        from source_email_links import verify_item_email_token
        kind, item_id = parts[2], parts[3]
        if kind not in ("event", "action") or not item_id:
            return [_violation("malformed_item_viewer", index)]
        if set(query) != {"u", "s", "t"} or not all(query.get(k) for k in ("u", "s", "t")):
            return [_violation("malformed_item_viewer", index)]
        if not verify_item_email_token(query["u"], kind, item_id,
                                       query["s"], query["t"]):
            return [_violation("invalid_item_signature", index)]
        if owner_id and query["u"] != owner_id:
            return [_violation("item_owner_mismatch", index)]
        if owner_id:
            try:
                if not _check_owner_mailbox(db, owner_id, query["u"]):
                    return [_violation("item_owner_not_authorized", index)]
                if not _check_item(db, owner_id, kind, item_id, query["s"]):
                    return [_violation("item_row_not_owned", index)]
            except LookupError:
                return [_violation("item_lookup_failed", index)]
        return []
    return [_violation("malformed_viewer_url", index)]


def validate_source_controls(html, *, owner_id=None, db=None,
                             base_url="https://dailynest.io",
                             require_context=False):
    """Return bounded violations for every rendered See email control."""
    try:
        parser = _AnchorParser()
        parser.feed(str(html or ""))
        anchors = parser.finish()
    except Exception:
        return [{"code": "malformed_html", "anchor": 0}]
    violations = []
    violations.extend(_violation("inert_email_control", index)
                      for index, _ in enumerate(parser.leaf_controls))
    for index, anchor in enumerate(anchors):
        if not _is_email_control(anchor):
            continue
        if require_context and (not owner_id or db is None):
            violations.append(_violation("delivery_context_unavailable", index))
            continue
        if require_context and not os.environ.get("SECRET_KEY"):
            violations.append(_violation("delivery_secret_unavailable", index))
            continue
        attrs = anchor.get("attrs") or {}
        if attrs.get("_duplicate_href"):
            violations.append(_violation("duplicate_href_attribute", index))
            continue
        violations.extend(_validate_viewer_url(
            attrs.get("href"), index, owner_id=owner_id, db=db,
            base_url=base_url))
    return violations


def assert_source_controls(html, *, owner_id=None, db=None,
                           base_url="https://dailynest.io",
                           require_context=True, diagnostics=None):
    violations = validate_source_controls(
        html, owner_id=owner_id, db=db, base_url=base_url,
        require_context=require_context)
    inert = [violation for violation in violations
             if violation.get("code") == "inert_email_control"]
    if diagnostics is not None:
        diagnostics.extend(inert)
    actionable = [violation for violation in violations
                  if violation.get("code") != "inert_email_control"]
    if actionable:
        raise SourceControlViolation(actionable, diagnostics=inert)
    return True


def source_control_diagnostic_counts(diagnostics, limit=100):
    """Return bounded non-blocking diagnostics for boundary logging."""
    counts = Counter(item.get("code", "unknown") for item in diagnostics or [])
    return {code: min(int(count), int(limit))
            for code, count in sorted(counts.items())}


# A letter must never be withheld from a family because one row's See email
# button can no longer be proven to point at that family's own mail. The
# validator above stays fail-closed, because it answers "are these bytes
# safe to send"; this answers the separate question "what is the safe
# version of these bytes". The offending control is rewritten in place as
# the SAME explicitly disabled label the renderer already emits for a row
# with no reachable source, which the validator treats as a non-blocking
# diagnostic and which `held_source_refresh.patch` can later upgrade back
# into a working link once the row is provable again. Every other byte of
# the letter is left exactly as it was rendered.
_DISABLED_CONTROL = ('<span aria-disabled="true" style="color:gray" '
                     'title="Original email unavailable">See email</span>')

# Disabling a control is only right when we have DETERMINED it is bad. These
# codes mean the opposite - that we could not check at all - and a letter must
# still fail closed on them, because a database blip would otherwise strip
# every working button off a letter and send it that way for good. They are
# transient by nature, so the existing hold-and-retry is the correct answer.
_UNDETERMINED_CODES = frozenset({
    "delivery_context_unavailable",
    "delivery_secret_unavailable",
    "owner_mailbox_lookup_failed",
    "item_owner_not_authorized",
    "item_lookup_failed",
    "forwarded_source_lookup_failed",
    "validation_failed_closed",
})


class _ControlSpanParser(HTMLParser):
    """Locate the exact source span of every rendered anchor."""

    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self._raw = raw
        self._line_start = [0]
        for line in raw.splitlines(keepends=True):
            self._line_start.append(self._line_start[-1] + len(line))
        self.spans = []
        self.unsafe = False
        self._open = []

    def _offset(self):
        line, col = self.getpos()
        if line < 1 or line > len(self._line_start):
            self.unsafe = True
            return len(self._raw)
        return min(self._line_start[line - 1] + col, len(self._raw))

    @staticmethod
    def _attributes(attrs):
        keys = [str(k).lower() for k, _ in attrs]
        out = {str(k).lower(): str(v or "") for k, v in attrs}
        if len(keys) != len(set(keys)) and "href" in keys:
            out["_duplicate_href"] = "1"
        return out

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        # A nested anchor is not valid HTML and the byte spans would not be
        # separable, so refuse the whole rewrite rather than guess.
        if self._open:
            self.unsafe = True
        start = self._offset()
        raw_tag = self.get_starttag_text() or ""
        self._open.append({
            "start": start,
            "inner_start": start + len(raw_tag),
            "attrs": self._attributes(attrs),
            "text": [],
        })

    def handle_startendtag(self, tag, attrs):
        if tag.lower() != "a":
            return
        start = self._offset()
        end = start + len(self.get_starttag_text() or "")
        self.spans.append({
            "start": start, "inner_start": end, "inner_end": end, "end": end,
            "attrs": self._attributes(attrs), "text": "",
        })

    def handle_endtag(self, tag):
        if tag.lower() != "a" or not self._open:
            return
        node = self._open.pop()
        node["inner_end"] = self._offset()
        close = self._raw.find(">", node["inner_end"])
        node["end"] = len(self._raw) if close < 0 else close + 1
        node["text"] = "".join(node["text"])
        self.spans.append(node)

    def handle_data(self, data):
        if self._open:
            self._open[-1]["text"].append(data)

    def finish(self):
        # An unterminated anchor has no provable end byte. Refuse.
        if self._open:
            self.unsafe = True
            self._open = []
        return self.spans


def neutralize_source_controls(html, *, owner_id=None, db=None,
                               base_url="https://dailynest.io"):
    """Disable only the See email controls that cannot be proven safe.

    Returns (html, codes). The input is returned untouched, with no codes,
    when nothing is wrong or when the rewrite cannot be done safely.
    """
    raw = str(html or "")
    if not raw:
        return raw, []
    try:
        parser = _ControlSpanParser(raw)
        parser.feed(raw)
        spans = parser.finish()
        parser.close()
    except Exception:
        return raw, []
    if parser.unsafe:
        return raw, []
    bad = []
    for span in spans:
        if not _is_email_control({"attrs": span["attrs"],
                                  "text": span["text"]}):
            continue
        if span["attrs"].get("_duplicate_href"):
            bad.append((span, ["duplicate_href_attribute"]))
            continue
        try:
            violations = _validate_viewer_url(
                span["attrs"].get("href"), 0, owner_id=owner_id, db=db,
                base_url=base_url)
        except Exception:
            violations = [_violation("validation_failed_closed", 0)]
        if not violations:
            continue
        span_codes = [v.get("code") for v in violations]
        if any(code in _UNDETERMINED_CODES for code in span_codes):
            return raw, []
        bad.append((span, span_codes))
    if not bad:
        return raw, []
    out, cursor, codes = [], 0, []
    for span, span_codes in sorted(bad, key=lambda item: item[0]["start"]):
        if span["start"] < cursor or span["end"] < span["start"]:
            return raw, []
        out.append(raw[cursor:span["start"]])
        out.append(_DISABLED_CONTROL)
        cursor = span["end"]
        codes.extend(span_codes)
    out.append(raw[cursor:])
    return "".join(out), sorted({c for c in codes if c})
