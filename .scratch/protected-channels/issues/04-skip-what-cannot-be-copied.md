# 04 — A protected post that can't be copied is skipped with a note in the master channel

**What to build:** A post arrives whole or is skipped with a reason: over the 50 MB cap, too long for the listener account, refused by Telegram, or still failing after three attempts.

**Blocked by:** 03.

**Status:** done

## Decisions

- [x] `CannotCopy(problem, detail)` from the seam: `too_large` (a file over the cap, found before any download), `too_long` (Telegram refuses the text or caption length), `no_answer` (no answer in time), `refused` (any other refusal).
- [x] `no_answer` is tried three times in all; the others skip at once. FloodWait, an ended session and an unreachable Telegram are handled as for forwards (the post stays in line).
- [x] A skipped pickup is settled: not picked up again in catch-up or when heard again.
- [x] The note, in the operator's master channel, in its turn: "Skipped a post from <channel>: <reason>." with the post's link for a public channel. Without a usable master channel it is dropped (a skipped post is not held), as other skip notes are.
- [x] Custom emoji: no note; Telegram sends the standard emoji.

## Tests

- [x] A video over 50 MB → no copy, nothing downloaded, one note naming the channel and the cap.
- [x] An album with one item over the cap → the whole post skipped, one note.
- [x] Caption too long → note; the marker deleted.
- [x] No answer twice, then success → one draft, no note; no answer three times → note.
- [x] After a skip, catch-up over the same post → not picked up again.
- [x] No master channel → no note, no error.

## Comments

**2026-12-20 (implemented):** notes and the alert are in `app/listener/protected.py`. The fake raises the problems; that Telethon's `MediaCaptionTooLongError` and `MessageTooLongError` become `too_long`, that a time limit becomes `no_answer`, and that a failed copy's marker is deleted are in `_TelethonClient.copy` and are not covered by a test (ticket 05).

**2026-12-20 — burst.** `docker compose run --rm backend pytest -m burst -s` (`backend/tests/test_burst.py`), on `feature/protected-channels`:

- The campaign burst as it was (150 posts, 40 products, no protected source): 150 posts in 65 s, shown at 9.2 to 9.3 and published at 18.0 to 18.5 posts a shortened minute, button answered after 30 to 60 ms, over three runs. The mixed burst: 150 posts in 61 s. Both as before this work.
- A burst with protected sources, new (`test_a_burst_with_protected_channels_…`): of 50 sources, 20 are protected with Copy protected posts on, 5 become protected after their first post, and one protected album has a file over the cap. A copy takes 0.2 s in the fake (3 s of a real burst at the test's scale of time). Over two runs: 139 of 150 posts reached the bot in 61 s (59 copies, 80 forwards, 1 skipped over the cap, 10 not picked up). The account's line was clear after about 14.5 s, where it clears in a second or two without copies, and the last forward left it after 10 to 13 s: forwards wait behind copies, as ADR-0013 accepts. Shown at 9.1 to 9.2 and published at 17.5 to 18.1 posts a shortened minute: the master channel's limit is still what bounds a burst, not the line. One note for the skipped post, nothing of it downloaded, one alert for each of the five sources, every copy and marker deleted, one post of each product published, no 429, no failed job, nothing left in line.
- **Found by the burst and fixed:** the "became protected" alert was queued before the mark was committed, so under load its job could run first, see the channel as not protected and say nothing (one of five alerts was lost). The alert is now queued after the commit (`protected.record` returns whether to alert; `protected.alert` queues it).
- Not done: a live burst on the testing deployment, and real copy times. The 0.2 s is an assumption; a channel that posts videos near the cap would hold the line far longer.
