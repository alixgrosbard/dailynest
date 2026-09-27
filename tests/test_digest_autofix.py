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
    def test_double_escaped_ampersand_collapses_to_glyph(self):
        # '&amp;amp;' is a stacked double-escape of '&amp;'. Collapsing the outer
        # layer leaves a single legit '&amp;', which we MUST keep (it's the one
        # of the protected four). So this stops at the legit ampersand entity.
        out, n = af._edit_text_nodes('<p>Jack &amp;amp; Lucie</p>',
                                     af._fix_entities_text)
        assert out == '<p>Jack &amp; Lucie</p>'
        assert n == 1

    def test_double_escaped_numeric_entity_collapses_to_glyph(self):
        # The double-escape '&amp;#x27;' should end up as the actual apostrophe,
        # not a still-literal '&#x27;'. Decode all the way to the glyph.
        out, _ = af._edit_text_nodes("<p>Jack&amp;#x27;s camp</p>",
                                     af._fix_entities_text)
        assert out == "<p>Jack's camp</p>"

    def test_double_escaped_arrow_collapses_to_arrow(self):
        out, _ = af._edit_text_nodes('<p>RSVP &amp;rarr; here</p>',
                                     af._fix_entities_text)
        assert out == '<p>RSVP → here</p>'

    def test_bare_named_entity_decoded_to_glyph(self):
        out, _ = af._edit_text_nodes('<p>RSVP &rarr; here</p>',
                                     af._fix_entities_text)
        assert out == '<p>RSVP → here</p>'

    def test_bare_numeric_entity_decoded_to_glyph(self):
        out, _ = af._edit_text_nodes("<p>Jack&#x27;s camp</p>",
                                     af._fix_entities_text)
        assert out == "<p>Jack's camp</p>"

    def test_bare_rsquo_decoded_to_glyph(self):
        out, _ = af._edit_text_nodes('<p>Jack&rsquo;s camp</p>',
                                     af._fix_entities_text)
        assert out == '<p>Jack’s camp</p>'

    def test_smart_quote_and_ellipsis_family_decoded(self):
        out, _ = af._edit_text_nodes(
            '<p>&ldquo;Field day&rdquo; and more&hellip;</p>',
            af._fix_entities_text)
        assert out == '<p>“Field day” and more…</p>'

    def test_legitimate_single_amp_untouched(self):
        # a real '&amp;' (renders as '&') is NOT followed by an entity -> kept.
        out, n = af._edit_text_nodes('<p>Steve &amp; Kate</p>',
                                     af._fix_entities_text)
        assert out == '<p>Steve &amp; Kate</p>'
        assert n == 0

    def test_dash_entities_map_to_house_form_not_glyph(self):
        # '&mdash;' must NOT become a raw em-dash (house rule: none, ever) -> it
        # collapses to the house separator; '&ndash;' in a range -> hyphen.
        out, _ = af._edit_text_nodes('<p>Camp &mdash; theme day</p>',
                                     af._fix_entities_text)
        assert out == '<p>Camp, theme day</p>'
        assert '—' not in out

    def test_emdash_entity_clears_the_gate(self):
        import digest_safety_gate as gate
        html = '<div>Pack a lunch &mdash; no nuts</div>'
        fixed, applied = af.apply_autofixes(html)
        assert not gate.check_em_dash(fixed)   # no em-dash glyph reaches the gate
        assert '—' not in fixed

    def test_double_escaped_emdash_entity_clears_the_gate(self):
        # Even a stacked double-escape of the em-dash entity ('&amp;mdash;' or
        # '&amp;amp;mdash;') must not leave a literal em-dash that trips the gate.
        import digest_safety_gate as gate
        for html in ('<div>x &amp;mdash; y</div>',
                     '<div>x&amp;amp;mdash;y</div>'):
            fixed, _ = af.apply_autofixes(html)
            assert '—' not in fixed
            assert not gate.check_em_dash(fixed)

    def test_structural_entities_left_alone(self):
        # &lt; &gt; &quot; are markup-essential -> never decoded.
        s = '<p>Use &lt;b&gt; for bold &amp; &quot;quotes&quot;</p>'
        out, n = af._edit_text_nodes(s, af._fix_entities_text)
        assert out == s
        assert n == 0

    def test_entity_fix_is_idempotent(self):
        s = '<p>Jack&amp;#x27;s &amp;rarr; &rsquo; &hellip;</p>'
        once, _ = af._edit_text_nodes(s, af._fix_entities_text)
        twice, n = af._edit_text_nodes(once, af._fix_entities_text)
        assert once == twice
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

    def test_intro_line_text_node_trimmed(self):
        # The intro/summary line is just another text node -> apply_autofixes
        # walks it like any other. A mid-thought cut on the intro is trimmed
        # only on hard evidence (an unresolved '-- frag' tail). We put no
        # space before the '--' so the em-dash softener's mid-dash rule
        # (which needs whitespace on both sides) doesn't eat the evidence
        # before the truncation pass sees it; this proves the TRUNCATION
        # pass still reaches the intro.
        html = ('<div class="intro">Here is what matters today and the '
                'pickup-- just le</div>')
        out, applied = af.apply_autofixes(html)
        assert out.endswith('…</div>')
        assert any(a['fix'] == 'truncation' for a in applied)

    def test_description_paragraph_trimmed(self):
        # Descriptions live in <p> text nodes -> covered by the same walk.
        html = ('<p class="desc">Send your child to school with a reusable '
                'water bottle-- just lab</p>')
        out, applied = af.apply_autofixes(html)
        assert out.endswith('…</p>')
        assert any(a['fix'] == 'truncation' for a in applied)
        assert any(a['fix'] == 'truncation' for a in applied)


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

    def test_bare_entities_decoded_end_to_end(self):
        html = ('<div>RSVP &rarr; here</div>'
                "<p>Jack&#x27;s camp &hellip;</p>")
        out, applied = af.apply_autofixes(html)
        assert '→' in out and '…' in out
        assert "Jack's" in out
        assert '&rarr;' not in out and '&#x27;' not in out
        assert any(a['fix'] == 'visible_entity' for a in applied)

    def test_entity_fix_never_grows_and_is_idempotent(self):
        html = ('<div>RSVP &rarr; &amp;rarr; &rsquo; &amp;amp; here</div>')
        once, _ = af.apply_autofixes(html)
        twice, applied2 = af.apply_autofixes(once)
        assert once == twice
        assert applied2 == []
        assert len(af._quote(once, 99999)) <= len(af._quote(html, 99999))
