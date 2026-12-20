# 01 — Schema: the protected mark, the copy choice and a pickup's token

**What to build:** Three additive columns, on the `migration` branch, merged into the feature branch (`docs/branching.md`, "Add a migration").

**Blocked by:** nothing.

**Status:** ready-for-agent

## Columns

- `listened_channels.protected` — boolean, default false. As Telegram last said: the chat has "Restrict saving content" on.
- `listened_channels.copy_protected` — boolean, default false. The operator's *Copy protected posts* choice for the channel.
- `listener_pickups.copy_token` — string, nullable. Set when the pickup is sent to the bot as a **Copy**: the token its marker message carries.

## Acceptance

- [ ] One migration, one Alembic head, runs on a database at the previous head.
- [ ] The released code runs unchanged on the new schema (defaults, nullable).
- [ ] Only models and the migration file are on `migration`.
