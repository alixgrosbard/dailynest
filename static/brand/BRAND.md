# DailyNest Brand Kit

Quick reference for logos, colors, typography, and voice.
**Visual version:** `DailyNest Brand Kit.html` (or https://dailynest.io/brand once published).

Updated April 2026 (v2).

---

## Logos

All logo files live in `/static/brand/`.

| File | When to use |
|---|---|
| `logo-horizontal.svg` | Default. **Web only** — nav bars, pages. Not email. |
| `logo-horizontal-336.png` | **Every email.** Gmail does not render SVG in email. 336x88 (2x of the 168x44 display size), transparent. Generated from `logo-horizontal.svg` by `scripts/build_logo_png.py` — re-run it after any brand refresh so the two never drift. |
| `logo-stacked.svg` | Social profile images, narrow contexts |
| `icon-only.svg` | Favicons, avatars, small spaces |
| `wordmark-only.svg` | When the icon doesn't fit |
| `logo-white.svg` | Dark backgrounds |
| `logo-blue-only.svg` | Single-color blue contexts |
| `logo-black.svg` | Print, fax, single-color black |
| `../app-icon.png` | Google OAuth consent, iOS home screen |

**Two-tone rule:** "Daily" is always blue (`#4A7AE5`), "Nest" is always coral (`#E8726A`). Never reverse.
**Clear space:** at least the height of the "D" on all sides.
**Minimum size:** 80px wide for the horizontal lockup, 24px for the icon.

---

## Colors

### Primary

| Name | Hex | Use |
|---|---|---|
| Nest Blue | `#4A7AE5` | Primary brand color, CTAs, links, italic emphasis |
| Blue Deep | `#3565C7` | Hover states, gradients, depth |
| Warm Coral | `#E8726A` | Accent. Logo eggs, eyebrows, emotional headlines |
| Coral Deep | `#D55A53` | Coral hover/focus, "don't" states |

### Soft tints

| Name | Hex | Use |
|---|---|---|
| Blue Soft | `#DCE7FB` | SCHOOL pill bg, inline code chips |
| Coral Soft | `#FBE6E1` | MEDICAL pill bg, accent blocks |
| Cream | `#FDF8F3` | **Page background** (replaces old `#FAFBFF`) |
| Cream Deep | `#F8F0E6` | Section bands, hover tint on cream |

### Neutrals

| Name | Hex | Use |
|---|---|---|
| Paper | `#FFFFFF` | Cards, containers, email bodies |
| Line | `#E4DCD0` | Dividers, card borders (warm — replaces `#EDF2F7`) |
| Text Mute | `#8A8A94` | Footer text, captions, meta |
| Text Dim | `#4A4A52` | Body copy on cream |
| Text | `#2A2A33` | Body copy on white cards |
| Ink | `#1A1A1F` | Hero headlines, mono logo |

### Category pills (digest items)

| Category | BG | Text |
|---|---|---|
| MEDICAL | `#FBE6E1` | `#C0392B` |
| SCHOOL | `#DCE7FB` | `#3565C7` |
| SOCIAL | `#F4E6EE` | `#8B4A6B` |
| SPORTS | `#E6F1ED` | `#2D6A4F` |
| DANCE | `#F4EFDA` | `#8A6914` |

### Email kid-color tokens

The daily digest (refined layout) tags each item with a per-kid pill and draws a
per-kid 3px bar in the week strip. Six distinguishable brand-family tints, tuned
against the cream page background `#FDF8F3` at both the pill weight (soft bg +
darker text) and the 3px bar weight (fg only, read as a colored rule). No cool
grays — the neutral gray `#C9C2B5` is reserved for Family/Unknown bars.

| # | Name | Pill BG | Text / bar (FG) |
|---|---|---|---|
| 1 | Sage (green) | `#E8EFDF` | `#506342` |
| 2 | Rose (coral) | `#F4E1E1` | `#8A4848` |
| 3 | Sand (gold) | `#F2E8D6` | `#7A6438` |
| 4 | Mist (slate-blue) | `#E5EBEF` | `#465B6A` |
| 5 | Plum (mauve) | `#EDE4F0` | `#6B4A78` |
| 6 | Denim (blue) | `#DCE6EE` | `#2F5C87` |

**Assignment rule:** by registration order in the `children` table (kid 1 → Sage,
kid 2 → Rose, and so on), stable across every digest so the same kid always reads
in the same color. Households with more than six kids wrap the palette. Family /
Unknown / shared-household items use the soft-blue "household" pill (`#DCE7FB` /
`#3565C7`) and the neutral gray bar (`#C9C2B5`), never a per-kid tint.

Source of truth: `KID_PILL_PALETTE` in `digest_sender.py`.

### CSS variables

Defined in `templates/base.html`:

```css
:root {
  --blue: #4A7AE5;
  --blue-deep: #3565C7;
  --blue-soft: #DCE7FB;
  --coral: #E8726A;
  --coral-deep: #D55A53;
  --coral-soft: #FBE6E1;
  --cream: #FDF8F3;
  --cream-deep: #F8F0E6;
  --paper: #FFFFFF;
  --ink: #1A1A1F;
  --text: #2A2A33;
  --text-dim: #4A4A52;
  --text-mute: #8A8A94;
  --line: #E4DCD0;
}
```

---

## Typography

### Fraunces (serif display)

For hero headlines, section titles, pullquotes, emotional moments.

- **Weights:** 400, 400 italic, 700, 700 italic
- **Import:** `family=Fraunces:ital,opsz,wght@0,9..144,400;0,9..144,700;1,9..144,400;1,9..144,700`

### Nunito (rounded sans)

For body, UI, buttons, navigation, eyebrows.

- **Weights:** 400, 500, 600, 700, 800
- **Import:** `family=Nunito:wght@400;500;600;700;800`

### Signature headline rhythm

The recurring move: **coral Fraunces upright** on the first phrase + **blue Fraunces italic** on the emphatic second phrase.

> Every kid email. *One daily briefing.*
> A few *questions.*
> Stop forgetting *picture day.*

### Scale

| Use | Font | Size | Weight |
|---|---|---|---|
| Hero headline | Fraunces | 88px (60px mobile) | 400 |
| Section headline | Fraunces | 48px (34px mobile) | 400 |
| Pullquote | Fraunces italic | 22–26px | 400 |
| Eyebrow | Nunito | 12px | 800 (uppercase, 2.4px tracking) |
| Body large | Nunito | 18px | 500 |
| Body | Nunito | 15–16px | 400–500 |
| Meta / caption | Nunito | 13px | 500 |

---

## Voice & tone

DailyNest sounds like a **calm, capable friend who gets it.** Not a product manager, not a caretaker, not a corporation.

### Do

- Speak in short, confident sentences.
- Use specific parent scenarios (picture day, permission slip, snack rules).
- Be warm but not saccharine.
- Give the user credit — they're busy, not helpless.
- Use contractions (you're, don't, we'll).
- Lead with the benefit, not the feature.

### Don't

- Use corporate phrases ("leverage", "optimize", "solution").
- Add exclamation points everywhere.
- Talk down to parents ("Don't worry — we've got you!").
- Use AI buzzwords gratuitously.
- Write long paragraphs on the landing page.
- Use emojis in body copy (okay sparingly in the product).

### Example rewrites

| Corporate / generic | DailyNest voice |
|---|---|
| "Our AI-powered solution optimizes your inbox" | "Every kid email. *One daily briefing.*" |
| "Don't worry, we've got you!" | "You're on top of it. *Enjoy your evening.*" |
| "Start your free trial today!" | "Your first digest arrives today." |
| "Revolutionize how you manage school communication" | "Stop forgetting *picture day.*" |

---

## Taglines

- **Primary:** Every kid email. One daily briefing.
- **Emotional:** Stop forgetting picture day.
- **Descriptive:** AI-powered daily email digest for busy parents.
- **Micro:** Every kid email, sorted.

---

## Don't

- Don't stretch or recolor the logo.
- Don't reverse the two-tone (Daily=blue, Nest=coral, always).
- Don't put the color logo on busy backgrounds — use mono.
- Don't reorder the wordmark (it's "DailyNest", never "Nest Daily").
- Don't lock a tagline into the logo.
- Don't use the old plum (`#4A2C5E`), cream (`#FFFDF9`), or peach (`#F4A77A`) — those were brand v0.
- Don't use the old cool-white background (`#FAFBFF`) or cool border (`#EDF2F7`) — everything is warm cream now.
