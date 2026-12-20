# 04 — A protected post that can't be copied is skipped with a note in the master channel

**What to build:** A post arrives whole or is skipped with a reason: over the 50 MB cap, too long for the listener account, refused by Telegram, or still failing after three attempts.

**Blocked by:** 03.

**Status:** ready-for-agent

## Decisions

- [ ] `CannotCopy(problem, detail)` from the seam: `too_large` (a file over the cap, found before any download), `too_long` (Telegram refuses the text or caption length), `no_answer` (no answer in time), `refused` (any other refusal).
- [ ] `no_answer` is tried three times in all; the others skip at once. FloodWait, an ended session and an unreachable Telegram are handled as for forwards (the post stays in line).
- [ ] A skipped pickup is settled: not picked up again in catch-up or when heard again.
- [ ] The note, in the operator's master channel, in its turn: "Skipped a post from <channel>: <reason>." with the post's link for a public channel. Without a usable master channel it is dropped (a skipped post is not held), as other skip notes are.
- [ ] Custom emoji: no note; Telegram sends the standard emoji.

## Tests

- [ ] A video over 50 MB → no copy, nothing downloaded, one note naming the channel and the cap.
- [ ] An album with one item over the cap → the whole post skipped, one note.
- [ ] Caption too long → note; the marker deleted.
- [ ] No answer twice, then success → one draft, no note; no answer three times → note.
- [ ] After a skip, catch-up over the same post → not picked up again.
- [ ] No master channel → no note, no error.
