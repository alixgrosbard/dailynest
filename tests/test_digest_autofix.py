"""Tests for digest_autofix — the deterministic, can't-make-it-worse pre-send
repair class (em-dash, double-escaped entity, mid-word truncation, exact dup row).

Invariants every fixer must keep: pure, idempotent, edits only text nodes (never
breaks HTML), and the orchestrator never GROWS the visible text."""

import digest_autofix as af


# --------------------------------------------------------------- em-dash

class TestEmDash:
    def test_mid_emdash_becomes_house_separator(self):
        out, n = af._edit_text_nodes('<p>Camp Ramapo — theme day</p>',
                                     af._soften_dashes_text)
        assert out == '<p>Camp Ramapo, theme day</p>'
        assert n == 1

    def test_digit_range_emdash_becomes_hyphen_not_comma(self):
        out, _ = af._edit_text_nodes('<td>3—5 PM</td>', af._soften_dashes_text)
        assert out == '<td>3-5 PM</td>'

    def test_en_dash_range_is_left_alone(self):
        # gate only flags '—'; a bare en-dash range stays.
        out, n = af._edit_text_nodes('<td>3–5 PM</td>', af._soften_dashes_text)
        assert out == '<td>3–5 PM</td>'
        assert n == 0

    def test_leading_and_trailing_dashes_stripped(self):
        out, _ = af._edit_text_nodes('<p>— sale ends —</p>', af._soften_dashes_text)
        assert out == '<p>sale ends</p>'

    def test_ai_double_hyphen_becomes_separator(self):
        out, _ = af._edit_text_nodes('<p>Today -- a big one</p>',
                                     af._soften_dashes_text)
        assert out == '<p>Today, a big one</p>'

    def test_clears_the_gate_em_dash_check(self):
        import digest_safety_gate as gate
        html = '<div>Pack a lunch — no nuts</div>'
        assert gate.check_em_dash(html)              # flags before
        fixed, applied = af.apply_autofixes(html)
        assert not gate.check_em_dash(fixed)         # cleared after
        assert any(a['fix'] == 'em_dash' for a in applied)


# --------------------------------------------------------------- entities

class TestEntities:
    def test_double_escaped_ampersand_decoded_once(self):
        out, n = af._edit_text_nodes('<p>Jack &amp;amp; Lucie</p>',
                                     af._fix_entities_text)
        assert out == '<p>Jack &amp; Lucie</p>'
        assert n == 1

    def test_double_escaped_numeric_entity_decoded_once(self):
        out, _ = af._edit_text_nodes("<p>Jack&amp;#x27;s camp</p>",
                                     af._fix_entities_text)
        assert out == "<p>Jack&#x27;s camp</p>"

    def test_legitimate_single_amp_untouched(self):
        # a real '&amp;' (renders as '&') is NOT followed by an entity -> kept.
        out, n = af._edit_text_nodes('<p>Steve &amp; Kate</p>',
                                     af._fix_entities_text)
        assert out == '<p>Steve &amp; Kate</p>'
        assert n == 0


# --------------------------------------------------------------- truncation

class TestTruncation:
    def test_trailing_dash_title_trimmed(self):
        out, _ = af._edit_text_nodes('<h2>Spring concert for the third gra —</h2>',
                                     af._trim_truncated_text)
        assert out.endswith('…</h2>')
        assert '—' not in out
        assert 'third' in out

    def test_normal_title_untouched(self):
        s = '<h2>Spring concert at 7pm in the gym.</h2>'
        out, n = af._edit_text_nodes(s, af._trim_truncated_text)
        assert out == s and n == 0

    def test_one_word_node_untouched(self):
        s = '<span>Photographing —</span>'   # < min chars OR single word
        out, _ = af._edit_text_nodes(s, af._trim_truncated_text)
        # short single-word fragment is left alone (conservative)
        assert '…' not in out or out == s


# --------------------------------------------------------------- duplicate row

class TestDuplicateRow:
    def _row(self, src, title):
        return (f'<div data-dn-src="dn-src:{src}:2026-07-01" '
                f'style="x">{title}</div>')

    def test_byte_identical_row_dropped(self):
        a = self._row('aaa', 'Field Day')
        html = f'<body>{a}{a}</body>'
        out, dropped = af._drop_exact_duplicate_rows(html)
        assert out.count('Field Day') == 1
        assert len(dropped) == 1

    def test_distinct_rows_kept(self):
        a = self._row('aaa', 'Field Day')
        b = self._row('bbb', 'Picture Day')
        html = f'<body>{a}{b}</body>'
        out, dropped = af._drop_exact_duplicate_rows(html)
        assert 'Field Day' in out and 'Picture Day' in out
        assert dropped == []


# --------------------------------------------------------------- orchestrator

class TestOrchestrator:
    def test_idempotent(self):
        html = '<div>Camp — theme day &amp;amp; more</div>'
        once, _ = af.apply_autofixes(html)
        twice, applied2 = af.apply_autofixes(once)
        assert once == twice
        assert applied2 == []          # second pass is a no-op

    def test_clean_html_is_unchanged_and_reports_nothing(self):
        html = '<div>Camp Ramapo, theme day</div>'
        out, applied = af.apply_autofixes(html)
        assert out == html and applied == []

    def test_never_grows_meaningfully(self):
        html = ('<div>Pack lunch — no nuts</div>'
                '<div>Jack &amp;amp; Lucie</div>')
        out, applied = af.apply_autofixes(html)
        before = len(af._quote(html, 99999))
        after = len(af._quote(out, 99999))
        assert after <= before + af.GROWTH_FLOOR    # bounded, not strictly <=
        assert applied

    def test_bare_em_dash_grows_one_char_and_is_still_applied(self):
        # The bug a strict never-grows guard would wrongly reject: a BARE em-dash
        # (no surrounding spaces) -> ', ' adds a char. It must STILL be applied.
        html = '<div>Camp Ramapo—theme day</div>'
        out, applied = af.apply_autofixes(html)
        assert out == '<div>Camp Ramapo, theme day</div>'
        assert any(a['fix'] == 'em_dash' for a in applied)

    def test_style_and_script_are_never_edited(self):
        html = ('<style>.x{content:"a — b"}</style>'
                '<script>var x = "y — z";</script>'
                '<div>Real — copy</div>')
        out, _ = af.apply_autofixes(html)
        assert 'a — b' in out          # style em-dash preserved
        assert 'y — z' in out          # script em-dash preserved
        assert 'Real, copy' in out     # only the body text node fixed

    def test_empty_and_none_safe(self):
        assert af.apply_autofixes('') == ('', [])
        assert af.apply_autofixes(None) == (None, [])
