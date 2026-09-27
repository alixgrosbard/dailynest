# Homepage production update handoff, September 9, 2026

## Outcome

The approved homepage direction from the merged onboarding prototype is now integrated into the real Flask/Jinja homepage. This is production-path code on `codex/homepage-production-update`, based on `e0882132b54e89c9916a236ba3a450b3dcabfb01`. Prepared for a new draft PR on September 9, 2026 ET. Not merged or deployed.

The normal R2/V3 homepage gets the two-line headline, concise lead, revised trust copy, and one stable mobile Gmail phone. Its ten-second loop moves from the full fictional inbox to highlighted family messages and directly to the public DailyNest briefing. Pause and Replay are real controls; reduced-motion visitors see the static briefing. The rejected opened-email practice screen and practice spotlight are absent.

The approved upright Lauren quote, concise How it works and partner copy, dark What makes the cut section, Capture from anywhere copy, and dark closing block are on the same production homepage path. Real signup, sign-in, sample, pricing, analytics, and campaign routing remain in the production template. The design draft's local links and demo pricing were not copied. Named campaign and `/remember` hero variants retain their existing copy and routing.

The shared company strip keeps its desktop marquee. At 600px and below it becomes a static, balanced two-column grid with seven unique visible marks, no fade, and no duplicate visible copies. Reduced motion now constrains the track and list to the available width before wrapping.

## Files

- `templates/landing.html`: production guards, copy, section order, real routes, and asset loading
- `templates/_homepage_hero_demo.html`: fictional Gmail-to-DailyNest phone markup
- `static/homepage-hero-demo.css`: hero motion, responsive layout, reduced motion, quote, dark sections
- `static/homepage-hero-demo.js`: Pause and Replay only
- `templates/_trusted_companies.html`: mobile and reduced-motion company layout
- `tests/test_landing.py`, `tests/test_landing_structure.py`, `tests/test_signup_v2.py`: production route and structure regressions

## Verification

Run:

```bash
python3 -m pytest -q tests/test_landing.py tests/test_landing_structure.py tests/test_back_to_school_landing.py tests/test_back_to_school_promo.py tests/test_signup_v2.py
```

Result: 232 passed in the implementation run and in the root reviewer's independent rerun. Two environment warnings remain: the test server has no `SECRET_KEY`, and the system Python links urllib3 to LibreSSL. There were no test failures. JavaScript syntax and whitespace checks also passed.

The actual Flask app was also served locally with its scheduler and provider credentials disabled. The temporary runner is outside git at `/tmp/dailynest_homepage_preview.py`:

```bash
PYTHONPATH=. python3 /tmp/dailynest_homepage_preview.py
```

- Normal page: `http://127.0.0.1:8766/`
- Forced reduced-motion diagnostic: `http://127.0.0.1:8766/?reduced_motion=1`

The query-string diagnostic changes returned CSS only in the temporary local runner. It is not part of the application.

## Limits

The focused tests render the actual `/` route through the Flask fixture and verify the approved content, production URLs, pricing preservation, signup V2 states, campaign boundaries, and static assets. Browser QA covered 1280px, 390px, and 320px widths, mobile menu behavior, Pause and Replay, the inbox-to-digest transition, price switching with real CTA query parameters, and the normal and forced reduced-motion logo layouts without horizontal overflow. This does not prove a Render deployment, authenticated provider behavior, a real Gmail connection, operating-system reduced-motion behavior, or physical-device rendering.
