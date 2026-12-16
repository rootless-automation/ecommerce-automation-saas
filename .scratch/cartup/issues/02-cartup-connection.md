# 02 — Cartup connection

**What to build:** The operator connects Cartup by pasting their Affise API key. The connection is checked and found expired like Daraz's. See `../spec.md` for the calls.

**Status:** ready-for-agent

**Blocked by:** 01

## Decisions

- **What is pasted:** the API key alone (32 hexadecimal characters; spaces around it are ignored). Anything else is refused with a reason for the operator.
- **On connecting,** `GET /3.0/partner/live-offers` is called with the key. The affiliate ID and the offer are read from the one live offer's `link` (`pid`, `offer_id`) and stored with the key in the vault.
  - A 403 → refused: the key is not valid.
  - No live offer, or more than one → refused, saying so. Never a guess.
- **Session check:** `GET /3.2/partner/me` with the key. 200 → working. 403 → **expired**, with "Cartup refused the API key. Copy the key from the API page of cartup.affise.com and paste it in the portal." Anything else → unknown (`SessionCheckFailed`).
- **Nothing from `partner/me` is stored or logged**: it carries the operator's personal data.
- **The key is never logged**, and never returned by the API after it is saved.
- **Test connection** converts a fixed Cartup product (ticket 03 makes the call; this ticket names the product).
- The hourly check, the expiry alert, reconnecting and disconnecting are the existing ones, per merchant.

## Open point

Saving a connection today reads the pasted text without calling the merchant (`credentials_from`). Cartup needs a call at that moment. Decide where it goes (a step of saving, for every adapter; a no-op for Daraz) when building.

## Tests

Seam: the portal's connection API against a fake Affise (`tests/fake_affise.py`), real Postgres, as `tests/test_daraz_connection.py`.

- [ ] A valid key → connected; the stored credentials carry the affiliate ID and the offer; the key is not in the answer.
- [ ] Not a key (wrong length, other characters, a cookie export) → refused with a reason, nothing saved.
- [ ] A key Affise refuses → refused, nothing saved.
- [ ] No live offer; two live offers → refused, each with its reason.
- [ ] Session check: 200 → active; 403 → expired once, one alert; a 500 or no answer → still active.
- [ ] Daraz's connection is untouched by any of it; `/api/connections/cartup` no longer answers "unknown merchant".

## Comments
