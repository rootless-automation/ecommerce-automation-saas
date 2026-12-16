# RememberedPost

**Table:** `remembered_posts`  
**Defined in:** `backend/app/models.py` (`RememberedPost`)

## Purpose

The products of a post that became a draft, kept after the draft is deleted, so that a later post from a listened channel with the same products is spotted as a Duplicate once this one is decided (ADR-0008, ADR-0011). One row per post that has product keys, hand forwards included.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | PK | |
| `user_id` | uuid | FK `users.id` | The operator |
| `fingerprint` | varchar(64) | | A hash of the post's set of product keys (`backend/app/duplicates.py` `fingerprint`) |
| `draft_id` | uuid | FK `drafts.id`, null, indexed | The post's draft while it exists: how the draft's outcome finds this row |
| `source` | varchar(255) | null | The listened channel's title when the post was picked up; null for a hand forward |
| `arrived_at` | timestamptz | | When the post's draft was recorded |
| `outcome` | varchar(32) | default `waiting` | `duplicates.Outcome`: `waiting`; `publishing` once its draft starts publishing, by a press or by itself; then the draft's final status, or `skipped` for a held draft dropped as too old |
| `decided_at` | timestamptz | null | When the draft started publishing, then when it finished or was rejected: the duplicate window runs from here. Null while it waits |

## Relationships

| Target | Type | Delete behaviour |
| --- | --- | --- |
| [`users`](user.md) | many-to-one | `ON DELETE CASCADE` |
| [`drafts`](draft.md) | many-to-one, optional | `ON DELETE SET NULL` |

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Read, Create | Once a draft's links are processed: find the most recent decided post with the same products inside the window (listened posts only), then remember this one | `backend/app/duplicates.py` `spot`, from `backend/app/links/drafts.py` `process_links` |
| Read | A listened draft is about to auto-publish: the same search again, under the operator's row lock | `backend/app/duplicates.py` `already_decided`, from `review.py` `_auto_publish` |
| Update | The draft starts publishing: the row becomes `publishing` | `backend/app/duplicates.py` `take`, from `review.py` `_auto_publish` and `_act` |
| Update | The draft is published, rejected, failed or skipped: the row takes the outcome | `backend/app/duplicates.py` `settle`, from `publishing.py` `finish`, `review.py` `_act`, `master_channel.py` `release_held` |
| Read | A post of the deal was decided, or its publishing ended: the waiting drafts with the same products get the note of the most recent decided post, or lose it | `backend/app/duplicates.py` `renote` (job `renote_duplicates`) |
| Delete | Each tick drops rows decided more than a week ago, and rows never decided that are that old and whose draft is gone | `backend/app/duplicates.py` `prune` |

## Notes

- Index `ix_remembered_posts_user_fingerprint` on `(user_id, fingerprint, arrived_at)`.
- Only a decided row makes a later post a Duplicate: `publishing`, or `published`, `partially_published`, `unconfirmed` or `rejected` with `decided_at` inside the window. `waiting` rows decided nothing, and readers never saw `failed` and `skipped` ones.
- `already_decided` and `take` lock the operator's `users` row (`FOR NO KEY UPDATE`) until the draft starts publishing, so of several drafts with the same products exactly one auto-publishes. `spot` takes no lock: two waiting posts are both first ones.
