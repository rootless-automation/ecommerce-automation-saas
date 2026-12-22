# Diagrams

Mermaid diagrams generated from the code. GitHub renders them inline.

## Architecture

| Diagram | File | Covers |
| --- | --- | --- |
| C4 system context | [c4-context.md](c4-context.md) | The operator, the system owner, and the outside systems: Telegram, Daraz, Cartup, link targets, the cron |
| C4 containers | [c4-container.md](c4-container.md) | Portal, backend process and database, with protocols, and what runs inside the backend process |
| Architecture overview | [architecture.md](architecture.md) | Inside the backend process (routes, job workers, listener, shared services), and the Render and Docker Compose deployments |
| Module dependency graph | [dependency-graph.md](dependency-graph.md) | Backend imports by layer, the two import cycles, the portal's files, and a table of every backend module's imports |

## Data

| Diagram | File | Covers |
| --- | --- | --- |
| ER diagrams | [er-diagram.md](er-diagram.md) | All 22 database tables: an overview, then one diagram each for identity and access, drafts and publishing, merchant connections, and listening |

## Sequence diagrams

Start with the two primary-flow files; the rest are setup and background flows around them.

| Flow | File | Covers |
| --- | --- | --- |
| Portal login | [sequence-auth.md](sequence-auth.md) | Login with Telegram, the session and CSRF check on every request, logout |
| Access request | [sequence-access-request.md](sequence-access-request.md) | A visitor asks for access; the system owner approves or declines in Telegram |
| Forward to review (primary, part 1) | [sequence-forward-to-review.md](sequence-forward-to-review.md) | Webhook records the forward, album assembly, link processing, skipped posts, duplicates, conversion, the post and summary in the master channel, held drafts, hand edits |
| Review and publish (primary, part 2) | [sequence-review-and-publish.md](sequence-review-and-publish.md) | Review buttons, at-most-once delivery to destination channels, the result, and how a decision reaches other drafts with the same products |
| Listening and auto-publish | [sequence-listening.md](sequence-listening.md) | A listened post becomes a pickup, the line of forwards, copies of protected channels' posts, auto-publish when clean, catch-up after downtime |
| Listener connection | [sequence-listener-connection.md](sequence-listener-connection.md) | Connecting a Telegram account (phone, code, 2FA), choosing listened channels, and the Copy protected posts switch |
| Merchant connection | [sequence-merchant-connection.md](sequence-merchant-connection.md) | Saving Daraz cookies or a Cartup API key, testing the connection, disconnecting |
| Channel registration | [sequence-channel-registration.md](sequence-channel-registration.md) | Registering a destination channel the bot publishes to, and the private master channel where drafts are reviewed |
| Background jobs and the tick | [sequence-background-jobs.md](sequence-background-jobs.md) | Startup, the cron-triggered tick, session checks and expiry alerts, and every job type by queue |
