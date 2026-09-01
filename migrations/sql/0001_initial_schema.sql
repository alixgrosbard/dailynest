-- Initial Postgres schema for DailyNest, translated from the live SQLite
-- schema as of 2026-07-16 (67 tables, verified against a prod row-count
-- query — see docs/handoffs/POSTGRES_MIGRATION_PLAN.md §0-§1).
--
-- Translation rules applied uniformly (see the plan doc §2 for the full
-- gotcha catalog this follows):
--   - INTEGER PRIMARY KEY AUTOINCREMENT -> BIGINT GENERATED ALWAYS AS IDENTITY
--     PRIMARY KEY. SQLite's rowid is always 64-bit regardless of the
--     declared type, so BIGINT (not INTEGER) is the faithful match, and it
--     costs nothing given the actual row counts involved.
--   - REAL -> DOUBLE PRECISION. SQLite's REAL is an 8-byte IEEE float;
--     Postgres's REAL is only 4-byte single precision. DOUBLE PRECISION is
--     the behavior-preserving match, not REAL.
--   - INTEGER-as-boolean columns (is_active, confirmed, done, etc.) stay
--     INTEGER, not BOOLEAN — the Python code compares them with `== 1` /
--     truthiness, not real bools, and upgrading the type would silently
--     change comparison semantics for no benefit.
--   - TEXT-typed JSON-blob columns (kids, facets, priorities, etc.) stay
--     TEXT, not JSONB — same reasoning: no behavior change, JSONB is a
--     genuinely separate future enhancement, not part of this migration.
--   - TIMESTAMP (not TIMESTAMPTZ) — the app writes naive timestamps
--     everywhere today (assumes server clock is UTC); TIMESTAMP is the
--     literal behavior-preserving translation. Revisit as a future
--     enhancement, not part of this migration.
--   - sqlite_sequence dropped entirely (SQLite-internal, no Postgres
--     equivalent).
--   - FOREIGN KEY / REFERENCES / UNIQUE / CHECK / composite PRIMARY KEY /
--     expression-based UNIQUE INDEX all carry over with no syntax changes
--     needed — confirmed by applying this file to a local Postgres 16
--     instance and inspecting `\d` output on every constraint type present.
--
-- IMPORTANT — FK enforcement gotcha (plan doc §2.2): SQLite never enforced
-- these REFERENCES clauses (no PRAGMA foreign_keys=ON anywhere in
-- database.py). Postgres enforces them for real. Phase 2's backfill MUST
-- run the orphan-scan from §2.2 before loading prod data through this
-- schema, or orphaned rows (confirmed to exist — see the advisor hub's
-- households/users mismatch finding, 2026-07-17) will fail to load.
--
-- Applied and verified against a local `dailynest_dev` Postgres 16 database
-- on 2026-07-17: 67 tables, 132 non-pkey indexes, 0 errors.

CREATE TABLE users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    google_id TEXT UNIQUE NOT NULL,
                    display_name TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_login TIMESTAMP,
                    digest_time TEXT DEFAULT '07:00',
                    timezone TEXT DEFAULT 'America/New_York',
                    onboarding_complete INTEGER DEFAULT 0,
                    is_active INTEGER DEFAULT 1
                , utm_source TEXT, utm_medium TEXT, utm_campaign TEXT, utm_content TEXT, landing_path TEXT, referer_url TEXT, signup_cohort TEXT, stripe_customer_id TEXT, stripe_subscription_id TEXT, trial_ends_at TIMESTAMP, digest_frequency TEXT DEFAULT 'daily', digest_days TEXT DEFAULT 'everyday', grandfathered INTEGER DEFAULT 0, priorities TEXT, watch_keywords TEXT, skip_topics TEXT, abandoned_billing_email_sent_at TIMESTAMP, incomplete_onboarding_email_sent_at TIMESTAMP, roster_confirmed_at TIMESTAMP, receives_school_weekly_recap TEXT, school_recap_days_per_kid TEXT, survey_answered_at TIMESTAMP, survey_dismissed_at TIMESTAMP, rollout_announce_sent_at TIMESTAMP, saturday_recap_enabled INTEGER DEFAULT 1, seen_first_saturday_recap INTEGER DEFAULT 0, first_assign_nudge_seen_at TIMESTAMP, partner_nudge_dismissed_at TIMESTAMP, explainer_dismissed_at TIMESTAMP, first_digest_started_at TIMESTAMP, kids_nudge_dismissed_at TIMESTAMP, household_id TEXT, role TEXT DEFAULT 'primary', invited_by_user_id TEXT, invite_accepted_at TIMESTAMP, partner_announcement_dismissed_at TIMESTAMP, email_unsubscribed_at TIMESTAMP, summer_camp_email_sent_at TIMESTAMP, camp_nudge_dismissed_at TIMESTAMP, reauth_required_at TIMESTAMP, reauth_email_sent_at TIMESTAMP, phone TEXT, sms_opted_in_at TIMESTAMP, pause_until TEXT);
CREATE TABLE user_tokens (
                    user_id TEXT PRIMARY KEY REFERENCES users(id),
                    access_token TEXT NOT NULL,
                    refresh_token TEXT,
                    token_expiry TIMESTAMP,
                    scopes TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE TABLE children (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    name TEXT NOT NULL,
                    school TEXT,
                    class_identifier TEXT,
                    keywords TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , allergies TEXT, activities TEXT, nicknames TEXT, grade INTEGER, household_id TEXT, camp TEXT, programs TEXT, programs_updated_at TIMESTAMP, current_grade TEXT, grade_confirmed_at TIMESTAMP, grade_advanced_at TIMESTAMP);
CREATE TABLE watched_senders (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    sender_pattern TEXT NOT NULL,
                    label TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , override_type TEXT, source TEXT DEFAULT 'manual', household_id TEXT);
CREATE TABLE blocked_senders (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    sender_email TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, sender_email)
                );
CREATE TABLE blocked_domains (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    domain TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, domain)
                );
CREATE TABLE demo_funnel_leads (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'demo_funnel',
                    signup_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    briefing_1_sent_at TIMESTAMP,
                    briefing_2_sent_at TIMESTAMP,
                    briefing_3_sent_at TIMESTAMP,
                    briefing_1_error TEXT,
                    briefing_2_error TEXT,
                    briefing_3_error TEXT,
                    clicked_oauth_from_briefing INTEGER,
                    clicked_oauth_at TIMESTAMP,
                    conversion_briefing INTEGER,
                    converted_at TIMESTAMP,
                    converted_user_id TEXT,
                    utm_source TEXT,
                    utm_medium TEXT,
                    utm_campaign TEXT,
                    utm_content TEXT
                );
CREATE TABLE processed_emails (
                    email_id TEXT,
                    user_id TEXT REFERENCES users(id),
                    subject TEXT,
                    sender TEXT,
                    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    -- UNIQUE, not PRIMARY KEY: user_id is nullable (legacy
                    -- single-user mode). Postgres requires every PRIMARY KEY
                    -- column to be NOT NULL even in a composite key; SQLite
                    -- does not enforce this for multi-column keys. UNIQUE
                    -- preserves the original behavior (NULLs never conflict
                    -- with each other, matching SQLite's actual runtime
                    -- semantics here) without changing behavior. See plan
                    -- doc §2.16.
                    UNIQUE (email_id, user_id)
                );
CREATE TABLE pending_events (
                    event_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    title TEXT NOT NULL,
                    description TEXT,
                    start_time TEXT NOT NULL,
                    end_time TEXT,
                    all_day INTEGER DEFAULT 0,
                    child_name TEXT,
                    source_email_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    confirmed INTEGER DEFAULT 0,
                    confirmed_at TIMESTAMP,
                    calendar_event_id TEXT
                , source_subject TEXT, source_sender TEXT, memory_type TEXT DEFAULT 'durable', household_id TEXT, dismissed_at TIMESTAMP, hidden_at TIMESTAMP, hidden_reason TEXT, user_unhidden_at TIMESTAMP, learned_score DOUBLE PRECISION DEFAULT 0.5, activity_type TEXT, priority INTEGER DEFAULT 0, critic_reviewed_at TIMESTAMP, thread_id TEXT, event_group_id INTEGER, canonical_key TEXT, canonical_id TEXT, demoted_start_time TEXT, demoted_end_time TEXT, date_authority INTEGER, judge_reviewed_at TIMESTAMP, attribution_evidence TEXT);
CREATE TABLE action_items (
                    item_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    task TEXT NOT NULL,
                    deadline TEXT,
                    urgency TEXT DEFAULT 'low',
                    child_name TEXT,
                    source_email_id TEXT,
                    source_subject TEXT,
                    item_type TEXT DEFAULT 'action',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    done INTEGER DEFAULT 0,
                    done_at TIMESTAMP
                , household_id TEXT, dismissed_at TIMESTAMP, hidden_at TIMESTAMP, hidden_reason TEXT, user_unhidden_at TIMESTAMP, learned_score DOUBLE PRECISION DEFAULT 0.5, activity_type TEXT, priority INTEGER DEFAULT 0, critic_reviewed_at TIMESTAMP, thread_id TEXT, event_group_id INTEGER, canonical_key TEXT, canonical_id TEXT, demoted_deadline TEXT, date_authority INTEGER, parent_actionable INTEGER, judge_reviewed_at TIMESTAMP, attribution_evidence TEXT);
CREATE TABLE digest_history (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    email_count INTEGER,
                    items_extracted INTEGER,
                    digest_content TEXT
                , household_id TEXT, digest_state TEXT, resend_message_id TEXT, opened_at TIMESTAMP, opens_count INTEGER DEFAULT 0);
CREATE TABLE digest_recipients (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    email TEXT NOT NULL,
                    name TEXT,
                    relationship TEXT,
                    is_active INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , household_id TEXT);
CREATE TABLE content_categories (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    category TEXT NOT NULL,
                    is_active INTEGER DEFAULT 1
                , household_id TEXT);
CREATE TABLE scan_jobs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    status TEXT NOT NULL DEFAULT 'pending',
                    results TEXT,
                    error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP
                );
CREATE TABLE learned_senders (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    domain TEXT NOT NULL,
                    classification TEXT NOT NULL,
                    confidence INTEGER DEFAULT 1,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP, household_id TEXT,
                    UNIQUE(user_id, domain)
                );
CREATE INDEX idx_learned_senders_user_domain ON learned_senders(user_id, domain);
CREATE TABLE discovered_kids (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    name TEXT NOT NULL,
                    inferred_school TEXT,
                    mention_count INTEGER DEFAULT 1,
                    sample_subjects TEXT,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    status TEXT DEFAULT 'pending',
                    UNIQUE(user_id, name)
                );
CREATE TABLE discovery_telemetry (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    digest_job_id TEXT,
                    path TEXT NOT NULL,
                    path_version INTEGER DEFAULT 1,
                    noticed_name TEXT,
                    mention_count_after INTEGER,
                    distinct_email_count INTEGER,
                    distinct_sender_count INTEGER,
                    surfaced INTEGER DEFAULT 0,
                    surface_type TEXT,
                    skip_reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    purged_at TIMESTAMP
                );
CREATE INDEX idx_discovery_telemetry_user_created ON discovery_telemetry(user_id, created_at);
CREATE INDEX idx_scan_jobs_user ON scan_jobs(user_id);
CREATE INDEX idx_processed_emails_user ON processed_emails(user_id);
CREATE INDEX idx_processed_emails_user_sender ON processed_emails(user_id, sender);
CREATE INDEX idx_pending_events_user ON pending_events(user_id);
CREATE INDEX idx_digest_history_user ON digest_history(user_id);
CREATE INDEX idx_children_user ON children(user_id);
CREATE INDEX idx_watched_senders_user ON watched_senders(user_id);
CREATE INDEX idx_blocked_senders_user ON blocked_senders(user_id);
CREATE INDEX idx_blocked_domains_user ON blocked_domains(user_id);
CREATE INDEX idx_digest_recipients_user ON digest_recipients(user_id);
CREATE INDEX idx_content_categories_user ON content_categories(user_id);
CREATE TABLE user_drips (
                    user_id TEXT NOT NULL REFERENCES users(id),
                    drip_number INTEGER NOT NULL,
                    scheduled_at TIMESTAMP NOT NULL,
                    sent_at TIMESTAMP,
                    status TEXT DEFAULT 'pending',
                    PRIMARY KEY (user_id, drip_number)
                );
CREATE INDEX idx_user_drips_pending ON user_drips(status, scheduled_at);
CREATE TABLE digest_jobs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    status TEXT NOT NULL DEFAULT 'running',
                    trigger_source TEXT DEFAULT 'manual',
                    error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP
                , retry_count INTEGER DEFAULT 0, parent_job_id TEXT, household_id TEXT);
CREATE INDEX idx_digest_jobs_user ON digest_jobs(user_id, created_at);
CREATE TABLE referrals (
                    id TEXT PRIMARY KEY,
                    referrer_user_id TEXT NOT NULL REFERENCES users(id),
                    referred_user_id TEXT NOT NULL REFERENCES users(id),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    status TEXT DEFAULT 'pending'
                );
CREATE INDEX idx_referrals_referrer ON referrals(referrer_user_id);
CREATE INDEX idx_referrals_referred ON referrals(referred_user_id);
CREATE TABLE child_history (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT,
                    item_type TEXT,
                    title TEXT NOT NULL,
                    detail TEXT,
                    item_date TEXT,
                    source_email_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , memory_type TEXT DEFAULT 'durable', household_id TEXT, source_sender TEXT);
CREATE INDEX idx_child_history_user_child ON child_history(user_id, child_name);
CREATE TABLE waitlist (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    source TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE TABLE processed_stripe_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT,
                    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events(user_id,   substr(coalesce(start_time, ''), 1, 10),   lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' ')));
CREATE TABLE extracted_entities (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT,
                    entity_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    name_normalized TEXT NOT NULL,
                    role_hint TEXT,
                    source_email_id TEXT,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    mention_count INTEGER DEFAULT 1, household_id TEXT,
                    UNIQUE(user_id, child_name, entity_type, name_normalized)
                );
CREATE INDEX idx_entities_user_child ON extracted_entities(user_id, child_name);
CREATE INDEX idx_entities_user_type ON extracted_entities(user_id, entity_type);
CREATE INDEX idx_entities_user_source_email ON extracted_entities(user_id, source_email_id);
CREATE TABLE email_events (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    resend_event_id TEXT UNIQUE,
                    resend_message_id TEXT,
                    event_type TEXT NOT NULL,
                    recipient_email TEXT,
                    digest_history_id TEXT,
                    user_id TEXT,
                    user_agent TEXT,
                    occurred_at TIMESTAMP,
                    received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    raw_payload TEXT
                );
CREATE INDEX idx_email_events_message ON email_events(resend_message_id);
CREATE INDEX idx_email_events_recipient ON email_events(recipient_email, event_type, occurred_at);
CREATE INDEX idx_email_events_user ON email_events(user_id, event_type, occurred_at);
CREATE TABLE affordance_clicks (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT,
                    item_kind TEXT,
                    item_id TEXT,
                    affordance TEXT,
                    source TEXT,
                    user_agent TEXT,
                    clicked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_aff_clicks_user ON affordance_clicks(user_id, clicked_at);
CREATE INDEX idx_aff_clicks_item ON affordance_clicks(item_kind, item_id, affordance);
CREATE TABLE claude_calls (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    caller TEXT,
                    model TEXT,
                    input_tokens INTEGER DEFAULT 0,
                    output_tokens INTEGER DEFAULT 0,
                    user_id TEXT,
                    called_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_claude_calls_called_at ON claude_calls(called_at);
CREATE INDEX idx_claude_calls_caller ON claude_calls(caller, called_at);
CREATE TABLE kid_profiles (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT NOT NULL,
                    current_school TEXT,
                    current_teacher TEXT,
                    current_grade TEXT,
                    current_classroom TEXT,
                    current_activities TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_source_email_id TEXT, household_id TEXT,
                    UNIQUE(user_id, child_name)
                );
CREATE INDEX idx_kid_profiles_user ON kid_profiles(user_id);
CREATE TABLE class_life_history (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT NOT NULL,
                    narrative TEXT NOT NULL,
                    headline_phrase TEXT,
                    source_email_id TEXT,
                    source_subject TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, child_name, source_email_id)
                );
CREATE INDEX idx_class_life_user_child ON class_life_history(user_id, child_name);
CREATE INDEX idx_class_life_user_created ON class_life_history(user_id, created_at DESC);
CREATE TABLE digest_parents (
                    parent_id        TEXT PRIMARY KEY,
                    user_id          TEXT NOT NULL REFERENCES users(id),
                    user_account_id  TEXT REFERENCES users(id),
                    recipient_id     TEXT REFERENCES digest_recipients(id),
                    display_name     TEXT NOT NULL,
                    email            TEXT,
                    kind             TEXT NOT NULL DEFAULT 'recipient',
                    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , household_id TEXT);
CREATE INDEX idx_digest_parents_user ON digest_parents(user_id);
CREATE UNIQUE INDEX idx_digest_parents_dedup ON digest_parents(user_id, kind, COALESCE(email, LOWER(display_name)));
CREATE TABLE item_assignments (
                    item_id        TEXT NOT NULL,
                    item_kind      TEXT NOT NULL CHECK(item_kind IN ('action','event')),
                    user_id        TEXT NOT NULL REFERENCES users(id),
                    parent_id      TEXT REFERENCES digest_parents(parent_id),
                    assigned_by    TEXT REFERENCES digest_parents(parent_id),
                    assigned_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP, household_id TEXT,
                    PRIMARY KEY (item_id, item_kind)
                );
CREATE INDEX idx_item_assignments_user ON item_assignments(user_id);
CREATE INDEX idx_children_household ON children(household_id);
CREATE INDEX idx_pending_events_household ON pending_events(household_id);
CREATE INDEX idx_action_items_household ON action_items(household_id);
CREATE INDEX idx_digest_history_household ON digest_history(household_id);
CREATE INDEX idx_digest_jobs_household ON digest_jobs(household_id);
CREATE INDEX idx_content_categories_household ON content_categories(household_id);
CREATE INDEX idx_watched_senders_household ON watched_senders(household_id);
CREATE INDEX idx_child_history_household ON child_history(household_id);
CREATE INDEX idx_digest_recipients_household ON digest_recipients(household_id);
CREATE INDEX idx_digest_parents_household ON digest_parents(household_id);
CREATE INDEX idx_item_assignments_household ON item_assignments(household_id);
CREATE INDEX idx_kid_profiles_household ON kid_profiles(household_id);
CREATE INDEX idx_extracted_entities_household ON extracted_entities(household_id);
CREATE INDEX idx_learned_senders_household ON learned_senders(household_id);
CREATE INDEX idx_users_household ON users(household_id);
CREATE TABLE briefing_snapshots (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    signups_today INTEGER DEFAULT 0,
                    signups_this_week INTEGER DEFAULT 0,
                    signups_last_week INTEGER DEFAULT 0,
                    mrr_cents INTEGER DEFAULT 0,
                    active_subscribers INTEGER DEFAULT 0,
                    digests_sent_24h INTEGER DEFAULT 0,
                    digests_failed_24h INTEGER DEFAULT 0,
                    customers_needing_attention INTEGER DEFAULT 0,
                    summary_text TEXT
                );
CREATE INDEX idx_briefing_snapshots_created ON briefing_snapshots(created_at DESC);
CREATE TABLE draft_events (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    blog_page_id TEXT NOT NULL,
                    blog_title TEXT,
                    event_type TEXT NOT NULL,
                    event_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    notes TEXT
                );
CREATE INDEX idx_draft_events_blog ON draft_events(blog_page_id);
CREATE INDEX idx_draft_events_date ON draft_events(event_date DESC);
CREATE TABLE social_posts (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    channel TEXT NOT NULL,
                    posted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    content_summary TEXT,
                    url TEXT,
                    related_blog_slug TEXT
                );
CREATE INDEX idx_social_posts_channel_date ON social_posts(channel, posted_at DESC);
CREATE INDEX idx_events_user_hidden ON pending_events(user_id, hidden_at);
CREATE INDEX idx_actions_user_hidden ON action_items(user_id, hidden_at);
CREATE TABLE dismiss_signals (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    item_kind TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    sender_domain TEXT,
                    sender_normalized TEXT,
                    title_hash TEXT,
                    dismissed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , source TEXT DEFAULT 'row');
CREATE INDEX idx_dismiss_signals_user ON dismiss_signals(user_id, dismissed_at DESC);
CREATE INDEX idx_dismiss_signals_sender ON dismiss_signals(user_id, sender_domain);
CREATE TABLE attribution_corrections (
                    id                          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id                     TEXT NOT NULL,
                    item_id                     TEXT NOT NULL,
                    item_kind                   TEXT NOT NULL,
                    source_email_id             TEXT,
                    sender_domain               TEXT,
                    field_changed               TEXT NOT NULL,
                    from_value                  TEXT,
                    to_value                    TEXT,
                    parser_confidence_at_time   DOUBLE PRECISION,
                    sender_lock_applied         INTEGER DEFAULT 0,
                    created_at                  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_attr_corr_user ON attribution_corrections(user_id, created_at DESC);
CREATE INDEX idx_attr_corr_sender ON attribution_corrections(user_id, sender_domain);
CREATE INDEX idx_attr_corr_field ON attribution_corrections(user_id, field_changed);
CREATE TABLE classification_outcomes (
                    id                              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id                         TEXT NOT NULL,
                    source_email_id                 TEXT NOT NULL,
                    sender_domain                   TEXT,
                    classifier_decision             TEXT NOT NULL,
                    classifier_confidence           DOUBLE PRECISION,
                    items_extracted_count           INTEGER DEFAULT 0,
                    user_action                     TEXT,
                    user_action_at                  TIMESTAMP,
                    observation_window_closed_at    TIMESTAMP,
                    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE UNIQUE INDEX idx_class_out_dedup ON classification_outcomes(user_id, source_email_id);
CREATE INDEX idx_class_out_resolver ON classification_outcomes(observation_window_closed_at, created_at);
CREATE INDEX idx_class_out_sender ON classification_outcomes(user_id, sender_domain);
CREATE TABLE sender_kid_bindings (
                    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id             TEXT NOT NULL,
                    domain              TEXT NOT NULL,
                    kid_name            TEXT NOT NULL,
                    correction_count    INTEGER DEFAULT 1,
                    last_corrected_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP, source TEXT DEFAULT 'correction',
                    UNIQUE(user_id, domain, kid_name)
                );
CREATE INDEX idx_skb_lookup ON sender_kid_bindings(user_id, domain, last_corrected_at DESC);
CREATE TABLE sender_kid_signals (
                    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id           TEXT NOT NULL,
                    sender_domain     TEXT NOT NULL,
                    email_id          TEXT NOT NULL,
                    signal_kind       TEXT NOT NULL,
                    signal_value      TEXT NOT NULL,
                    kid_match         TEXT,
                    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, email_id, sender_domain, signal_kind, signal_value)
                );
CREATE INDEX idx_sks_user_sender ON sender_kid_signals(user_id, sender_domain, kid_match);
CREATE INDEX idx_sks_recent ON sender_kid_signals(user_id, created_at DESC);
CREATE TABLE admin_actions (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    action_type TEXT NOT NULL,
                    target_user_id TEXT,
                    target_user_email TEXT,
                    parameters TEXT,
                    result_summary TEXT,
                    rows_affected INTEGER,
                    ip_address TEXT,
                    actor_note TEXT
                );
CREATE INDEX idx_admin_actions_created ON admin_actions(created_at DESC);
CREATE INDEX idx_admin_actions_target ON admin_actions(target_user_id, created_at DESC);
CREATE TABLE learned_patterns (
                    id                       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id                  TEXT NOT NULL,
                    feature_type             TEXT NOT NULL,
                    feature_value            TEXT NOT NULL,
                    state                    TEXT NOT NULL DEFAULT 'observed',
                    exposure_count           INTEGER DEFAULT 0,
                    dismiss_count            INTEGER DEFAULT 0,
                    positive_count           INTEGER DEFAULT 0,
                    baseline_dismiss_rate    DOUBLE PRECISION,
                    net_signal               DOUBLE PRECISION,
                    first_observed_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    became_candidate_at      TIMESTAMP,
                    became_active_at         TIMESTAMP,
                    revoked_at               TIMESTAMP,
                    revoked_reason           TEXT,
                    last_computed_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP, display_label TEXT, evidence_dismisses INTEGER, evidence_exposures INTEGER, evidence_window_days INTEGER, activated_at TIMESTAMP, activation_footer_sent_at TIMESTAMP,
                    UNIQUE(user_id, feature_type, feature_value)
                );
CREATE INDEX idx_learned_patterns_user_state ON learned_patterns(user_id, state);
CREATE INDEX idx_learned_patterns_recompute ON learned_patterns(last_computed_at);
CREATE INDEX idx_pending_events_user_created ON pending_events(user_id, created_at DESC);
CREATE INDEX idx_action_items_user_created ON action_items(user_id, created_at DESC);
CREATE INDEX idx_pending_events_user_activity ON pending_events(user_id, activity_type);
CREATE INDEX idx_action_items_user_activity ON action_items(user_id, activity_type);
CREATE INDEX idx_dismiss_signals_item ON dismiss_signals(item_kind, item_id);
CREATE INDEX idx_attribution_corrections_item ON attribution_corrections(item_kind, item_id);
CREATE TABLE lup_aggregator_runs (
                    id                   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    run_id               TEXT NOT NULL,
                    user_id              TEXT NOT NULL,
                    started_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at         TIMESTAMP,
                    status               TEXT NOT NULL DEFAULT 'in_progress',
                    patterns_observed    INTEGER DEFAULT 0,
                    patterns_candidate   INTEGER DEFAULT 0,
                    patterns_active      INTEGER DEFAULT 0,
                    patterns_revoked     INTEGER DEFAULT 0,
                    items_in_window      INTEGER DEFAULT 0,
                    duration_ms          INTEGER,
                    error                TEXT,
                    UNIQUE(run_id, user_id)
                );
CREATE INDEX idx_lup_runs_user_completed ON lup_aggregator_runs(user_id, completed_at DESC);
CREATE INDEX idx_lup_runs_run_id ON lup_aggregator_runs(run_id);
CREATE TABLE engagement_events (
                    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id      TEXT NOT NULL,
                    item_kind    TEXT NOT NULL,
                    item_id      TEXT NOT NULL,
                    event_type   TEXT NOT NULL,
                    target_value TEXT,
                    source       TEXT,
                    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_engagement_events_item ON engagement_events(item_kind, item_id);
CREATE INDEX idx_engagement_events_user ON engagement_events(user_id, created_at DESC);
CREATE TABLE filtered_items (
                    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id           TEXT NOT NULL,
                    item_kind         TEXT NOT NULL,
                    item_id           TEXT NOT NULL,
                    matched_patterns  TEXT,
                    final_score       DOUBLE PRECISION,
                    digest_send_id    INTEGER,
                    filtered_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                , item_title_snapshot TEXT, source_sender_snapshot TEXT);
CREATE INDEX idx_filtered_items_user ON filtered_items(user_id, filtered_at DESC);
CREATE INDEX idx_filtered_items_item ON filtered_items(item_kind, item_id);
CREATE INDEX idx_digest_history_state ON digest_history(digest_state, sent_at DESC);
CREATE INDEX idx_digest_history_resend ON digest_history(resend_message_id);
CREATE TABLE pending_form_submissions (
                    token TEXT PRIMARY KEY,
                    target_url TEXT NOT NULL,
                    form_data_json TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_pending_form_created ON pending_form_submissions(created_at);
CREATE TABLE households (
                    id TEXT PRIMARY KEY,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    primary_user_id TEXT NOT NULL,
                    billing_tier TEXT NOT NULL DEFAULT 'individual',
                    stripe_subscription_id TEXT,
                    timezone TEXT NOT NULL DEFAULT 'America/New_York',
                    digest_time TEXT NOT NULL DEFAULT '07:00',
                    digest_frequency TEXT NOT NULL DEFAULT 'daily',
                    digest_days TEXT NOT NULL DEFAULT 'everyday',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (primary_user_id) REFERENCES users(id)
                );
CREATE TABLE household_invites (
                    id TEXT PRIMARY KEY,
                    household_id TEXT NOT NULL,
                    inviter_user_id TEXT NOT NULL,
                    partner_email TEXT NOT NULL,
                    partner_first_name TEXT,
                    token TEXT NOT NULL UNIQUE,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP NOT NULL,
                    accepted_at TIMESTAMP,
                    accepted_user_id TEXT,
                    cancelled_at TIMESTAMP,
                    FOREIGN KEY (household_id) REFERENCES households(id),
                    FOREIGN KEY (inviter_user_id) REFERENCES users(id)
                );
CREATE INDEX idx_household_invites_token ON household_invites(token);
CREATE INDEX idx_household_invites_household ON household_invites(household_id);
CREATE TABLE pdf_retry_queue (
                    user_id TEXT REFERENCES users(id),
                    gmail_id TEXT,
                    attempts INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_attempt_at TIMESTAMP,
                    -- UNIQUE, not PRIMARY KEY — same nullable-composite-key
                    -- reasoning as processed_emails above (plan doc §2.16).
                    UNIQUE (user_id, gmail_id)
                );
CREATE TABLE camp_backfill_queue (
                    user_id TEXT,
                    gmail_id TEXT,
                    status TEXT DEFAULT 'pending',
                    attempts INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    -- UNIQUE, not PRIMARY KEY — same reasoning (plan doc §2.16).
                    UNIQUE (user_id, gmail_id)
                );
CREATE INDEX idx_camp_backfill_status ON camp_backfill_queue(status, attempts);
CREATE TABLE learned_marketing_senders (
                    domain TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'active',
                    score INTEGER DEFAULT 0,
                    reason TEXT,
                    sample_subjects TEXT,
                    user_count INTEGER DEFAULT 0,
                    family_events INTEGER DEFAULT 0,
                    first_flagged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_learned_marketing_status ON learned_marketing_senders(status);
CREATE TABLE radar_items (
                    item_id TEXT PRIMARY KEY,
                    household_id TEXT,
                    user_id TEXT REFERENCES users(id),
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    date TEXT,
                    time TEXT,
                    end_date TEXT,
                    kids TEXT,
                    facets TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    status_reason TEXT,
                    category TEXT,
                    description TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP
                , change_log TEXT, org TEXT);
CREATE INDEX idx_radar_items_user_status ON radar_items(user_id, status);
CREATE INDEX idx_radar_items_household ON radar_items(household_id);
CREATE TABLE observations (
                    obs_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    source_email_id TEXT,
                    doc_ref TEXT,
                    extracted TEXT,
                    spans TEXT,
                    parse_version INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_observations_user ON observations(user_id);
CREATE INDEX idx_observations_email ON observations(source_email_id);
CREATE TABLE obs_links (
                    link_id TEXT PRIMARY KEY,
                    obs_id TEXT NOT NULL REFERENCES observations(obs_id),
                    item_id TEXT NOT NULL REFERENCES radar_items(item_id),
                    decision TEXT NOT NULL,
                    confidence DOUBLE PRECISION,
                    decided_by TEXT,
                    guard_verdict TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_obs_links_item ON obs_links(item_id);
CREATE INDEX idx_obs_links_obs ON obs_links(obs_id);
CREATE TABLE capture_log (
                    log_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    gmail_id TEXT,
                    sender TEXT,
                    subject TEXT,
                    verdict TEXT NOT NULL,
                    tier TEXT,
                    reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_capture_log_user ON capture_log(user_id, created_at DESC);
CREATE TABLE detected_camps (
                    user_id TEXT REFERENCES users(id),
                    domain TEXT NOT NULL,
                    camp_name TEXT,
                    confidence DOUBLE PRECISION,
                    signals TEXT,
                    first_seen TIMESTAMP,
                    last_seen TIMESTAMP,
                    email_count INTEGER DEFAULT 0,
                    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    dismissed_at TIMESTAMP,
                    -- UNIQUE, not PRIMARY KEY — same nullable-composite-key
                    -- reasoning as processed_emails above (plan doc §2.16).
                    UNIQUE (user_id, domain)
                );
CREATE INDEX idx_detected_camps_user ON detected_camps(user_id, dismissed_at);
CREATE TABLE radar_run_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    user_email TEXT,
                    digest_json TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_radar_run_snapshots_email ON radar_run_snapshots(user_email, created_at DESC);
CREATE INDEX idx_radar_run_snapshots_user ON radar_run_snapshots(user_id, created_at DESC);
CREATE TABLE code_test_sends (
                    send_key TEXT PRIMARY KEY,
                    email TEXT,
                    done_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE TABLE radar_compare_results (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    run_date TEXT NOT NULL,
                    user_email TEXT NOT NULL,
                    result_json TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_radar_compare_results_email ON radar_compare_results(user_email, created_at DESC);
CREATE TABLE held_digests (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    user_email TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    reasons TEXT,
                    html TEXT,
                    subject TEXT,
                    text_body TEXT,
                    recipients TEXT,
                    status TEXT DEFAULT 'held',
                    rerun_attempted_at TIMESTAMP,
                    rerun_attempted_commit TEXT,
                    reminder_sent_at TIMESTAMP,
                    released_at TIMESTAMP
                , resolved_followup_sent_at TIMESTAMP,
                    release_claimed_at TIMESTAMP,
                    delivery_state TEXT,
                    digest_history_id BIGINT);
CREATE INDEX idx_held_digests_status ON held_digests(status, created_at DESC);
CREATE INDEX idx_held_digests_user ON held_digests(user_id, status, created_at DESC);
CREATE TABLE digest_quality_events (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id TEXT,
                    user_email TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    kind TEXT NOT NULL,
                    detail TEXT,
                    severity TEXT
                );
CREATE INDEX idx_quality_events_day ON digest_quality_events(created_at, kind);
CREATE TABLE event_entities (
                    entity_id        TEXT PRIMARY KEY,
                    user_id          TEXT NOT NULL,
                    household_id     TEXT,
                    
                    
                    
                    
                    
                    title            TEXT,
                    entity_kind      TEXT NOT NULL DEFAULT 'event',  
                    event_date       TEXT,          
                    org_domain       TEXT,          
                    kids             TEXT,          
                    activity_type    TEXT,
                    block_key        TEXT,          
                    source_email_ids TEXT,          
                    mention_count    INTEGER NOT NULL DEFAULT 0,
                    first_seen       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_event_entities_user ON event_entities(user_id, entity_kind);
CREATE INDEX idx_event_entities_blockkey ON event_entities(user_id, entity_kind, block_key);
CREATE INDEX idx_event_entities_date ON event_entities(user_id, event_date);
CREATE TABLE entity_links (
                    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    entity_id     TEXT NOT NULL,
                    user_id       TEXT NOT NULL,
                    item_kind     TEXT NOT NULL,   
                    item_id       TEXT NOT NULL,   
                    linked_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(item_kind, item_id)
                );
CREATE INDEX idx_entity_links_entity ON entity_links(entity_id);
CREATE TABLE qa_findings (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    run_date TEXT NOT NULL,
                    user_email TEXT,
                    bucket TEXT,
                    severity TEXT,
                    check_id TEXT,
                    message TEXT,
                    digest_date TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_qa_findings_run_date ON qa_findings(run_date, bucket);
CREATE TABLE editor_actions (
                    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id             TEXT,
                    user_email          TEXT,
                    digest_history_id   INTEGER,
                    item_kind           TEXT,
                    item_id             TEXT,
                    action              TEXT NOT NULL,
                    from_value          TEXT,
                    to_value            TEXT,
                    reason_class        TEXT,
                    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_editor_actions_user ON editor_actions(user_id, created_at DESC);
CREATE TABLE sms_optouts (
                    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    phone      TEXT NOT NULL,
                    user_id    TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(phone)
                );
CREATE INDEX idx_sms_optouts_phone ON sms_optouts(phone);
CREATE TABLE sms_log (
                    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    direction    TEXT NOT NULL,   
                    phone_last4  TEXT,
                    body_preview TEXT,
                    status       TEXT,
                    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
CREATE INDEX idx_sms_log_created ON sms_log(created_at);
CREATE TABLE sms_moments (
                    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    user_id    TEXT NOT NULL REFERENCES users(id),
                    local_date TEXT NOT NULL,   
                    purpose    TEXT NOT NULL,   
                    item_keys  TEXT,            
                    status     TEXT NOT NULL DEFAULT 'claimed',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    sent_at    TIMESTAMP,
                    UNIQUE(user_id, local_date, purpose)
                );
