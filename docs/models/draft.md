# Draft

**Table:** `drafts`  
**Defined in:** `backend/app/models.py` (`Draft`)

## Purpose

A forwarded or listened post waiting to be converted, reviewed and published. It carries the post's content at each stage and the Telegram message IDs of what the operator sees. A draft is deleted once it is finished.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | PK | |
| `user_id` | uuid | FK `users.id`, indexed | The operator |
| `operator_chat_id` | bigint | | The operator's private chat with the bot: where alerts about the draft go |
| `review_chat_id` | bigint | null | The chat the draft's post and review summary are in: the operator's master channel as it was when the draft was first posted (ADR-0006). Null until then, and while the draft is held. The operator chat for drafts shown there before master channels |
| `forwarded_content` | jsonb | | The post as forwarded (`ForwardedContent.to_json()`) |
| `processed_content` | jsonb | null | The post once its links are processed; null until then |
| `publishable_content` | jsonb | null | The post as it will be published, links converted; null until then |
| `status` | varchar(32) | | `DraftStatus`: `collecting`, `converting`, `held` (converted, but the operator has no usable master channel to post it in), `ready`, `publishing` |
| `preview_message_ids` | jsonb | default `[]` | Message IDs of the draft's post in its review chat (`review_chat_id`) |
| `media_group_id` | varchar(64) | null | The album the parts share |
| `album_parts` | jsonb | default `[]` | Parts received so far, as `{message_id, content}` |
| `last_part_at` | timestamptz | null | When the last album part arrived |
| `listened_channel_id` | uuid | FK `listened_channels.id`, null | The listened channel it was picked up from; null for a manual forward |
| `approval_mode` | varchar(32) | default `manual` | `ApprovalMode`, fixed when the draft is recorded |
| `auto_published_from` | varchar(255) | null | Set when it starts auto-publishing: the source named in the result line |
| `review_note` | varchar(255) | null | Lines for the top of the review summary: which decided post has the same products (first, starting "Same products as"; `backend/app/duplicates.py`), and why an auto draft is waiting for review (the auto-publish limit) |
| `hand_edited` | boolean | default false | Someone edited the draft's post in the master channel while it waited: the edited post (`publishable_content`) is published as it is, and its failed links are no longer retried (`backend/app/review.py` `handle_edit`) |
| `duplicate` | boolean | default false | A Duplicate (ADR-0008, ADR-0011): a listened post with the same products as one decided within the duplicate window. Never auto-publishes; `review_note` names the decided post. Set when its links are processed (`spot`), at the moment it would auto-publish (`already_decided`), or when another post of the deal is decided (`renote`), which also clears it after a publishing that failed everywhere. Never set for a hand forward (`backend/app/duplicates.py`) |
| `summary_message_id` | bigint | null | The message with the review buttons |
| `ack_message_id` | bigint | null | The "Converting…" message, deleted once the preview is up |
| `created_at` | timestamptz | default now | |
| `updated_at` | timestamptz | default now, updated on change | |

## Relationships

| Target | Type | Delete behaviour |
| --- | --- | --- |
| [`users`](user.md) | many-to-one | `ON DELETE CASCADE` |
| [`listened_channels`](listened-channel.md) | many-to-one, optional | `ON DELETE SET NULL` |
| [`link_results`](link-result-row.md) | one-to-many | deleted with the draft |
| [`deliveries`](delivery.md) | one-to-many | deleted with the draft |
| [`telegram_updates`](telegram-update.md) | one-to-many | `draft_id` set null |
| [`remembered_posts`](remembered-post.md) | one-to-one, optional | `draft_id` set null |

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Create | Record a single forwarded post as a `converting` draft | `backend/app/drafts.py` `record_forward` |
| Create | The first part of an album makes a `collecting` draft; later parts append to it under a row lock | `backend/app/drafts.py` `record_album_part` |
| Read | A redelivered update finds the draft already made for it | `backend/app/drafts.py` `record_forward` |
| Update | Assemble the album parts into one post and move to `converting` | `backend/app/albums.py` `flush_album_job` |
| Update | Store the processed post once its links are classified | `backend/app/links/drafts.py` `process_links` |
| Read | Find the draft's operator before converting its links | `backend/app/links/conversion.py` `convert` |
| Update | Record the "Converting…" acknowledgement | `backend/app/review.py` `_acknowledge` |
| Update | Fix the chat the draft is shown in (the operator's master channel) once it is converted | `backend/app/review.py` `_show_for_review` |
| Update | Record the post, the summary and move to `ready` | `backend/app/review.py` `_show` |
| Update | No usable master channel: clear what was shown and move to `held` | `backend/app/review.py` `_hold` |
| Update, Delete | The master channel works again: held drafts go back to `converting` to be posted, and those older than the catch-up window are deleted | `backend/app/master_channel.py` `release_held` |
| Update | The post was edited in the master channel while the draft waited: store it as the content to publish and mark the draft hand-edited | `backend/app/review.py` `handle_edit` |
| Read | Redraw the summary of a hand-edited draft | `backend/app/review.py` `redraw_summary_job` |
| Update | Record the post an auto-published draft gets in the master channel | `backend/app/publishing.py` `post_auto_published` |
| Update | Start auto-publishing, or fall back to manual with a review note when the limit is reached | `backend/app/review.py` `_auto_publish` |
| Update | A review button moves the draft to `publishing` or back to `converting` (retry) | `backend/app/review.py` `_act`; `backend/app/publishing.py` `start` |
| Delete | The operator rejects the draft | `backend/app/review.py` `_act` |
| Read | Find drafts left in `publishing` to resume at startup and on each tick | `backend/app/publishing.py` `resume_interrupted` |
| Read | Read the content to send, once per job, and the summary to update | `backend/app/publishing.py` `post_auto_published`, `_content`, `show_progress` |
| Delete | Publishing finished: the result is reported and the draft is deleted | `backend/app/publishing.py` `finish` |

## Notes

- Partial unique index `uq_drafts_collecting_album` on `(user_id, media_group_id) WHERE status = 'collecting'`: one collecting draft per operator and album.
- `DraftStatus` also defines `published`, `partially_published`, `failed`, `unconfirmed` and `rejected`. These are final outcomes that are logged as the row is deleted and are never stored.
- Migration `0002` moved update deduplication off this table with raw SQL (the dropped `source_update_id` column).
- The three content columns hold the post up to three times, so code that needs only where the draft stands loads it without them (`backend/app/drafts.py` `without_content`; reading the post from a draft loaded so raises), and publishing reads the one copy it sends (`CONTENT_TO_PUBLISH`, `content_to_publish`). An album part is appended to `album_parts` in the database, without reading the earlier parts (`backend/app/drafts.py` `record_album_part`). See `docs/research/database-egress-after-the-health-check-fix.md`.
