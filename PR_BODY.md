## Summary

End-to-end multi-account household feature. One DailyNest subscription can pair two real user accounts, each contributing their Gmail. Events, action items, dismissals, kids, and calendar adds are shared at the household level.

- **New billing tier:** $25/month annual (or $28/month) for paired non-grandfathered households. Existing grandfathered users pair at no upcharge.
- **Existing customers:** silently migrated to 1-person households on first boot. No user-facing change unless/until they click "Add another inbox" in the dashboard.
- **Homepage:** new "Scan one inbox / Scan both parents' inboxes" tier toggle on landing.html so new visitors can sign up directly for the household plan.

Spec: `docs/superpowers/specs/2026-05-23-multi-account-household-design.md`
Plan: `docs/superpowers/plans/2026-05-24-multi-account-household.md`

## What changed (8 phases, 30 commits)

| Phase | What shipped |
|---|---|
| 1. Schema + backfill | `households` + `household_invites` tables, `household_id` on 14 state tables, idempotent auto-backfill, dry-run script |
| 2. Per-household pipeline | `run_digest_for_household` thin wrapper + scheduler façade (1-person = byte-identical) |
| 3. Pairing flow backend | Branded invite email, `/household/invite`, `/pair/<token>` trust page, accept route, OAuth-callback partner branch, "you're in" page |
| 4. Billing | Stripe household prices ($300/yr + $28/mo), `upgrade_to_household` with grandfathered short-circuit + cadence-aware proration, cancel webhook deactivates whole household |
| 5. Dashboard UX | "Add another inbox" pill (conditional on solo primary) + tooltips on both pills + 4-branch pricing modal + dismissable banner + partner billing guard |
| 6. Homepage | Tier toggle + JS refactor + `?plan=household&cadence=monthly` wires through checkout |
| 7. Admin endpoints | `POST /admin/household/unpair`, `POST /admin/household/merge` |
| 8. Docs + announcement | CLAUDE.md updated, `scripts/send_household_announcement.py` ready for existing-customer outreach |

## Deferred (documented in code)

The original PR draft flagged the merge digest pipeline and the household scheduler as deferred — both shipped in the last two commits after the review pass. The current shape:

- `run_digest_for_household` actually merges both inboxes, calls `dedup_raw_emails`, parses once, sends ONE digest to all household recipients. Solo households shortcut to the legacy path (byte-identical).
- The scheduler iterates `db.get_active_households()` and registers one `digest_household_<id>` job per household. Legacy per-user `digest_<user_id>` jobs are cleaned up on boot.

Genuinely deferred to a future pass (not blocking launch):
- **Week Ahead Sunday-recap jobs remain per-user** — separate job from the daily digest; not affected by the household work. Will move to household-level when that surface gets its own refactor.
- **`digest_jobs` row attribution** — paired-household runs are attributed to the primary's user_id. Fine for now; if a partner-discovered email becomes the digest hero, attribution may feel slightly off in `/admin`. Phase-2 polish.

## Test plan

- [ ] **Migration dry-run on prod snapshot** — snapshot `/var/data/dailynest.db` from Render, copy locally, run `python scripts/dryrun_household_migration.py /tmp/snapshot.db` → expect "Dry-run OK — migration is safe."
- [ ] **End-to-end pairing test** — create a test Gmail. Log in as test primary. Click "Add another inbox" pill → fill modal → check the partner inbox for the branded invite → click pair link → OAuth → confirm partner user exists in the right household with `role='partner'`. Next scheduled digest hits both inboxes.
- [ ] **Dedup test** — forward the same school email to both test inboxes. Run the household's digest. Verify only one event extracted and only one Claude parse call billed.
- [ ] **Stripe test-mode billing test** — test customer on individual annual → trigger pair-accept → verify subscription items modify to household annual with correct proration. Then set `billing_tier='grandfathered'` before accept → confirm Stripe is NOT touched.
- [ ] **Scheduler test** — after pairing, confirm exactly one APScheduler job exists for the household (no leftover per-user jobs).
- [ ] **Cancellation test** — cancel primary's Stripe sub via portal → webhook fires → confirm both users `is_active=0` and household `is_active=0`.
- [ ] **Token-revoke test** — invalidate the partner's stored token. Run digest. Verify it sends from only the primary's inbox + admin log line appears (`household_inbox_degraded`).
- [ ] **Homepage tier toggle** — load `/`. Toggle "Scan one inbox" / "Scan both parents' inboxes" + Annual/Monthly. All 4 combos show correct price + cadence line. CTA href params update.
- [ ] **Mother's Day variant unchanged** — load the Mother's Day variant. Confirm the tier toggle is NOT present, only the Annual/Monthly toggle.

## Files

- 30 commits adding `households` + `household_invites` tables, 39 new tests across 5 new test files (`test_households.py`, `test_pairing_flow.py`, `test_household_billing.py`, `test_landing.py`, `test_parser_dedup.py`).
- All household-related tests passing (81/81).
- No pre-existing tests broken.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
</content>
</invoke>