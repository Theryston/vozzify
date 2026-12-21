-- Grants apply to this database only. Reapply after a --no-acl restore.
BEGIN;
SET LOCAL lock_timeout = '3s';
DO $$
BEGIN
  IF current_database() <> 'vozzify' THEN
    RAISE EXCEPTION 'Unexpected reporting database';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'metabase_reader') THEN
    CREATE ROLE metabase_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
      NOINHERIT NOREPLICATION NOBYPASSRLS;
    COMMENT ON ROLE metabase_reader IS 'Vozzify Metabase reporting';
  ELSIF NOT EXISTS (
    SELECT FROM pg_roles r WHERE r.rolname = 'metabase_reader'
      AND shobj_description(r.oid, 'pg_authid') = 'Vozzify Metabase reporting'
      AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR rolreplication)
      AND NOT EXISTS (SELECT FROM pg_auth_members m WHERE m.member = r.oid)
  ) THEN
    RAISE EXCEPTION 'Unexpected existing reporting role';
  END IF;
END
$$;
-- Default Metabase pool (15) plus two independent connection checks.
ALTER ROLE metabase_reader CONNECTION LIMIT 17;
ALTER ROLE metabase_reader SET default_transaction_read_only = on;
ALTER ROLE metabase_reader SET statement_timeout = '60s';
ALTER ROLE metabase_reader SET idle_in_transaction_session_timeout = '90s';
ALTER ROLE metabase_reader SET work_mem = '2MB';
GRANT CONNECT ON DATABASE vozzify TO metabase_reader;
GRANT USAGE ON SCHEMA public, drizzle TO metabase_reader;
GRANT SELECT ON drizzle.__drizzle_migrations TO metabase_reader;
-- Events are also queryable through their monthly partitions.
DO $$
DECLARE
  partition_name regclass;
BEGIN
  FOR partition_name IN
    SELECT inhrelid::regclass FROM pg_catalog.pg_inherits WHERE inhparent = 'public.events'::regclass
  LOOP
    EXECUTE format('GRANT SELECT ON %s TO metabase_reader', partition_name);
  END LOOP;
END
$$;
GRANT SELECT ON
  public.albums, public.album_artists, public.album_discs, public.album_tracks,
  public.artists, public.benefits, public.daily_practice_streaks, public.editorial_pin_history,
  public.editorial_pin_tracks, public.editorial_pins, public.events, public.legacy_album_ids,
  public.legacy_artist_ids, public.legacy_personal_imports, public.legacy_processing_admissions,
  public.legacy_processing_origins, public.legacy_recording_imports, public.legacy_recording_plan_runs,
  public.legacy_relationship_imports, public.legacy_track_ids, public.legacy_user_imports,
  public.plan_benefits, public.plan_catalog_settings, public.plans, public.practice_attempts,
  public.practice_heartbeats, public.private_practice_attempts, public.private_track_notes,
  public.track_artist_credit_resolutions, public.track_artists,
  public.track_association_events, public.track_contributions, public.track_contributors,
  public.track_cooccurrences, public.track_external_links, public.track_favorites,
  public.track_lyric_lines, public.track_lyric_words, public.track_notes, public.track_releases,
  public.track_search_index_events, public.track_tags, public.track_views, public.track_works,
  public.tracks, public.user_acquisitions, public.user_follows, public.user_practice_preferences
TO metabase_reader;
GRANT SELECT (id, username, name, email, image, role, locale, time_zone, daily_practice_target_seconds,
  show_summary_section, show_practice_history_section, show_favorites_section,
  email_verified, visitor_id, last_practice_heartbeat_at, created_at, updated_at)
  ON public.users TO metabase_reader;
GRANT SELECT (user_id, created_at, updated_at, expires_at) ON public.sessions TO metabase_reader;
GRANT SELECT (expires_at, created_at, updated_at) ON public.verifications TO metabase_reader;
GRANT SELECT (platform, user_id, revision, created_at, updated_at)
  ON public.push_device_installations TO metabase_reader;
GRANT SELECT (platform, user_id, revision, active) ON public.push_devices TO metabase_reader;
GRANT SELECT (id, user_id, duration_ms, processing_status, processing_progress,
  detector_version, created_at, updated_at) ON public.private_tracks TO metabase_reader;
GRANT SELECT (id, user_id, created_at, updated_at) ON public.subscription_history TO metabase_reader;
GRANT SELECT (user_id, provider_id, created_at, updated_at) ON public.accounts TO metabase_reader;
GRANT SELECT (id, created_at, updated_at) ON public.billing_events TO metabase_reader;
GRANT SELECT (id, user_id, created_at, updated_at, trial_used_at) ON public.billing_customers TO metabase_reader;
GRANT SELECT (id, plan_id, cycle, currency, amount, current, created_at, updated_at)
  ON public.plan_prices TO metabase_reader;
GRANT SELECT (id, plan_id, status, lease_until, created_at, updated_at)
  ON public.plan_sync_operations TO metabase_reader;
GRANT SELECT (id, user_id, plan_id, price_id, cycle, currency, amount, provider_status,
  status, paid_membership, current_period_start, current_period_end, cancel_at_period_end,
  created_at, updated_at, trial_days, has_paid_invoice, recovery_started_at)
  ON public.subscriptions TO metabase_reader;
GRANT SELECT (id, subscription_id, user_id, plan_id, price_id, cycle, currency, amount,
  effective_at, applied, agreed, created_at, updated_at)
  ON public.subscription_changes TO metabase_reader;
GRANT SELECT (id, sequence, subscription_id, user_id, old_price_id, new_price_id,
  old_amount, new_amount, notice_status, notice_started_at, notice_sent_at, effective_at,
  notice_attempt, next_reconcile_at, schedule_status, created_at, updated_at)
  ON public.subscription_price_changes TO metabase_reader;
GRANT SELECT (legacy_track_id, source_created_at, source_creator_id, recording_mbid,
  status, rationale, skip_reason, created_at, updated_at)
  ON public.legacy_recording_plans TO metabase_reader;
GRANT SELECT (id, track_id, status, failure_code, resume_from, video_id, video_source,
  started_at, finished_at, created_at, updated_at, contributors_notified_at, detector_version)
  ON public.track_processings TO metabase_reader;

-- Existing cards expand "*" and test pitch_curve_url IS NOT NULL. Preserve
-- that predicate without exposing file locations or external job identifiers.
CREATE SCHEMA IF NOT EXISTS vozzify_reporting AUTHORIZATION vozzify;
CREATE OR REPLACE VIEW vozzify_reporting.track_processings WITH (security_barrier = true) AS
SELECT id, track_id, status, failure_code, resume_from, video_id, video_source,
  started_at, finished_at, created_at, updated_at, contributors_notified_at, detector_version,
  CASE WHEN pitch_curve_url IS NOT NULL THEN '[redacted]'::text END AS pitch_curve_url
FROM public.track_processings;
GRANT USAGE ON SCHEMA vozzify_reporting TO metabase_reader;
GRANT SELECT ON vozzify_reporting.track_processings TO metabase_reader;
ALTER ROLE metabase_reader IN DATABASE vozzify SET search_path = vozzify_reporting, public;
COMMIT;
