# Render + Supabase hosting, Postgres as the only data store, external tick for timed work

The original brief (v2.1, §4.1, §10) planned Docker Compose on a VPS with Redis/ARQ, MinIO, and Next.js. The first sprint has to run with no credit card, so we use one Render free web service (FastAPI: API, bot webhook, publishing, scheduler), a Render static site for the React (Vite) portal, and Supabase free Postgres. Postgres also holds the job queue and the affiliate-link cache, so there is no Redis. No media is stored, because the bot republishes by Telegram `file_id`. A free service sleeps when idle, so an external cron (cron-job.org) calls `POST /tick` every minute to fire scheduled posts and merchant session checks.

## Consequences

- When the service is asleep, the first forwarded post can take 30–60 s to appear while it starts. Telegram retries the webhook, so the post is not lost.
- After the first sprint we move to a paid Render plan. `/tick` then switches to a Render Cron Job (or stays as it is), and the service no longer sleeps. The Postgres-only design stays. Redis comes back only if load shows it is needed.
- **Sprint 1 (2026-11-29):** the cron calls `/tick` every 6 hours, not every minute. Scheduled posts, which need the one-minute tick, are out of scope for sprint 1 (spec, "Out of Scope"), and the 6-hourly merchant session checks need nothing faster. Move the cron to every minute when scheduled posts arrive; session checks then still run only when due (`CONNECTION_CHECK_DUE_AFTER_SECONDS`).
- **Phase 2 (2026-12-03):** the listener (ADR-0005) holds a Telegram connection open all the time, so the web service moves to a paid Render plan that never sleeps, and the listener runs inside it. `/tick` is no longer needed to wake the service; it stays for timed work. Postgres stays the only data store.
- **Keeping Daraz logins alive (2026-12-09):** merchant session checks are due every hour, not every 6 hours, so an idle login stays in use and an expiry is found sooner (`docs/research/daraz-cookie-auto-capture.md`, step 1). On the free setup the cron calls `/tick` every hour. Where it already calls every minute, nothing changes: checks run only when due.
