---
Status: accepted (2026-12-06), amended 2026-12-09: `development` is also tested on a hosted test environment, and tags are annotated. How-to: `docs/branching.md`.
---

# Every branch starts from `main`, is tested in a disposable `development`, and lands on `main` on its own

The client only ever sees `main`, and Render deploys nothing else, so `main` is the source of truth. Work is released in batches: several changes are tested together, then released together. One developer does all of it. From now on every branch is cut from `main`, merged into `development` to be tested with the rest of the batch, and then merged into `main` by its own pull request. `development` itself is never merged into `main`.

## Decisions

- **Every branch is cut from `main`.** Features, fixes, chores, docs and hotfixes alike. Nothing is branched from `development`.
- **Each branch lands on `main` on its own** (per-feature promotion), by a squash-merged pull request: one commit per change, reverted with one `git revert`. A branch that fails testing is simply not merged. The branch is deleted after it lands and never reused.
- **`development` is a disposable test bed.** Nothing flows out of it: it is not branched from and not merged into any branch. A conflict when a branch goes in is resolved in that merge. It is reset to `main` after every release, and it is the one place a force-push is normal.
- **A branch is brought up to date by merging `main` into it,** not by rebasing: a rebase rewrites commits `development` already holds.
- **Schema changes are written on one `migration` branch,** which holds model changes and migration files only. A feature branch that needs one is cut from `main` and merges `migration` into itself. This keeps the migrations in one numbered line, which two branches cut from the same `main` would break.
- **Migrations are additive only:** new tables, and new columns that are nullable or have a default. A later migration can land before an earlier one's feature, taking the earlier schema change with it, so every migration must be safe to deploy ahead of the code that uses it. `migration` is updated from `main` before a new migration is written, and reset to `main` when everything on it has landed.
- **A hotfix may skip `development`.** It fixes something broken on `main` that the client can see, is as small as possible, and holds no migration. It goes straight to `main`, and is then merged into `development` so the batch is tested with it.
- **A release is deliberate.** Render's auto-deploy is off. The batch's branches land on `main`, the checks are run once on the result, it is tagged with an annotated tag `release-YYYY-MM-DD`, deployed by hand, and `development` is reset and `migration` merged back into it.
- **The checks are run by hand:** one Alembic head, the backend tests, the portal build. There is no CI.
- **Testing is local, then hosted** (amended 2026-12-09). The batch on `development` runs first with Docker Compose and a database that is wiped at each reset, then on a hosted test environment on free Render and Supabase plans, with its own bot, database and secrets (`docs/deployment-testing.md`). Each build deployed there gets an annotated tag `test-YYYY-MM-DD`. A branch lands on `main` only after it has passed there. `development` never touches the production database: its migrations are not final.
- **A change that needs unreleased work waits** until that work is on `main`. If the two are one deliverable they are one branch. Otherwise the second branch merges the first into itself and may not land before it.
- **Names:** `feature/`, `fix/`, `hotfix/`, `chore/`, `docs/`, then `<issue>-<slug>`; the issue number is left out when there is none.
- **On GitHub,** `main` takes changes by pull request only, with force-pushes and deletion blocked, and the repository allows squash merges only.

## Considered Options

- **Merge `development` into `main` as one release**: rejected. `main` would get exactly what was tested, but dropping one failed change means reverting it on `development` and testing again.
- **No `development`; short-lived branches straight to `main`**: rejected. Changes are tested and released as a batch.
- **Branch from `development`**: rejected. `main` is what the client has, so everything starts there.
- **Required CI on pull requests to `main`**: rejected for now. It would test the combination that lands on `main`; the checks by hand before each release stand in for it.
- **A staging service on Render**: rejected at first, adopted 2026-12-09 as the hosted test environment. It needs a second bot, database and set of secrets, but testers trying a batch with real Telegram channels and Daraz accounts find what local testing doesn't.
- **Lightweight release tags**: rejected 2026-12-09. They name a commit and nothing else; an annotated tag also records who tagged it, when, and what the build holds, at no extra cost.
- **Renumber a migration when its branch lands**: rejected in favour of the `migration` branch, which gives the order when the migration is written.
- **A local pre-push hook**: rejected. It guards one clone, and the pull-request rule on `main` covers the case that matters.

## Consequences

- The combination that reaches `main` has not run anywhere before: a batch is tested on `development`, but `main` gets its branches one by one, perhaps without the ones that failed. The checks on `main` before the tag are the only guard, and they are run by hand.
- A conflict resolved when merging into `development` may have to be resolved again when the branch is updated from `main`.
- A rejected feature's migration stays in the line, and its unused table or column reaches the client's database with the next migration that lands. A later migration removes it.
- Renames, drops and new required columns can't be done in one step. They take an additive migration, a release, and a later clean-up.
- After a squash, a branch stacked on the landed one still holds its original commits, so updating it from `main` can show conflicts in files that are in fact the same. `main`'s version is the one to take.
- Rolling back means redeploying the previous tag. The database is not rolled back; additive migrations are what let the older code run on the newer schema.
- The local test database has applied migrations that may never land, so it is wiped at each reset.
- The hosted test database follows production's rules: kept across resets, never rolled back, and a migration is never edited or deleted once pushed. Testers don't set up again for each batch. It may hold migrations that `main` doesn't have yet, so `migration` is merged back into `development` at each reset; otherwise the test backend could not find the database's revision and would not start.
- `development`'s commits leave the branch at each reset. The `test-` tags keep each tested build reachable.
