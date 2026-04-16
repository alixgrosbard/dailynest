# DailyNest Brand Kit

Quick reference for logos, colors, typography, and voice.

View the visual version at: **https://dailynest.io/brand**

---

## Logos

All logo files live in `/static/brand/`.

| File | When to use |
|---|---|
| `logo-horizontal.svg` | Default logo for web, email, nav bars |
| `logo-stacked.svg` | Social media profile images, narrow contexts |
| `icon-only.svg` | Favicons, avatars, small spaces |
| `wordmark-only.svg` | When the icon doesn't fit or is used separately |
| `logo-white.svg` | On dark backgrounds (dark hero, photos) |
| `logo-blue-only.svg` | Single-color blue for limited palettes |
| `logo-black.svg` | Print, faxes, single-color black contexts |
| `../app-icon.png` | Google OAuth consent screen, iOS home screen |

**Clear space:** Give the logo at least the height of the "D" as padding on all sides.
**Minimum size:** 80px wide for the horizontal lockup. 24px for the icon alone.

---

## Colors

### Primary

| Name | Hex | Use |
|---|---|---|
| Nest Blue | `#4A7AE5` | Primary brand color, CTAs, links |
| Blue Deep | `#3565C7` | Hover states, gradients |
| Warm Coral | `#E8726A` | Accent, highlights, eggs in logo |
| Coral Light | `#FFF0EF` | Soft accent backgrounds |

### Neutrals

| Name | Hex | Use |
|---|---|---|
| Page Background | `#FAFBFF` | Site and page backgrounds |
| White | `#FFFFFF` | Cards, containers |
| Border | `#EDF2F7` | Borders, dividers |
| Text Secondary | `#6B6B7B` | Meta text, subheads |
| Text Primary | `#2B2B35` | Body text, headings |
| Ink | `#1A202C` | Hero headlines, monochrome logo |

### CSS variables

Defined in `templates/base.html`:

```css
:root {
  --blue: #4A7AE5;
  --blue-deep: #3565C7;
  --coral: #E8726A;
  --coral-light: #FFF0EF;
  --bg: #FAFBFF;
  --white: #FFFFFF;
  --text: #2B2B35;
  --text-secondary: #6B6B7B;
  --border: #EDF2F7;
}
```

---

## Typography

### Fraunces (serif display)

Used for hero headlines, section titles, emotional moments.

- **Weights used:** 400 (regular), 700 (bold), italic
- **Google Fonts:** https://fonts.google.com/specimen/Fraunces
- **Import:** `family=Fraunces:ital,opsz,wght@0,9..144,400;0,9..144,700;1,9..144,400`

### Nunito (rounded sans)

Used for body text, UI, buttons, navigation.

- **Weights used:** 400, 500, 600, 700, 800
- **Google Fonts:** https://fonts.google.com/specimen/Nunito
- **Import:** `family=Nunito:wght@400;500;600;700;800`

### Scale

| Use | Font | Size | Weight |
|---|---|---|---|
| Hero headline | Fraunces | 48px (34px mobile) | 700 |
| Section headline | Fraunces | 38px (28px mobile) | 700 |
| Eyebrow | Nunito | 16px | 700 (uppercase, letter-spacing 1.5px) |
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
| "Our AI-powered solution optimizes your inbox" | "Every kid email, one daily briefing" |
| "Don't worry, we've got you!" | "You're on top of it. Enjoy your evening." |
| "Start your free trial today!" | "Your first digest arrives today." |
| "Revolutionize how you manage school communication" | "Stop forgetting picture day." |

---

## Taglines

**Primary:** One daily email. Every kid update.
**Emotional:** Stop forgetting picture day.
**Descriptive:** AI-powered daily email digest for busy parents.
**Micro:** Every kid email, one daily briefing.

---

## Don't

- Don't stretch the logo.
- Don't change the logo colors.
- Don't put the color logo on busy backgrounds — use white or black monochrome.
- Don't reorder the wordmark (it's always "DailyNest", never "Nest Daily").
- Don't add a tagline locked into the logo — taglines are separate.
- Don't use plum (#4A2C5E), cream (#FFFDF9), or peach (#F4A77A) — those are the old brand.
