# 02 — Cartup connection

**What to build:** The operator connects Cartup by pasting their Affise API key. The connection is checked and found expired like Daraz's. See `../spec.md` for the calls.

**Status:** done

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

## Open point (settled while building)

Saving a connection read the pasted text without calling the merchant (`credentials_from`). Cartup needs a call at that moment, so `credentials_from` is now asynchronous for every adapter and may ask the merchant; Daraz's still only reads the paste.

## Tests

Seam: the portal's connection API against a fake Affise (`tests/fake_affise.py`), real Postgres, as `tests/test_daraz_connection.py`.

- [x] A valid key → connected; the stored credentials carry the affiliate ID and the offer; the key is not in the answer.
- [x] Not a key (wrong length, other characters, a cookie export) → refused with a reason, nothing saved.
- [x] A key Affise refuses → refused, nothing saved.
- [x] No live offer; two live offers → refused, each with its reason.
- [x] Session check: 200 → active; 403 → expired once, one alert; a 500 or no answer → still active.
- [x] Daraz's connection is untouched by any of it; `/api/connections/cartup` no longer answers "unknown merchant".

## Comments

**2026-12-16 (implemented, branch `feature/14-cartup-integration`):**

- **Adapter** (`backend/app/links/cartup.py`): `credentials_from` (the key's shape, then `live-offers`), `check_session` (`partner/me`), and `generate` (the short-link call). `generate` was ticket 03's, built here because Test connection needs it; ticket 03 is left with switching Cartup on for posts.
- **Stored credentials:** `{"api_key", "affiliate_id", "offer_id"}`, sealed by the vault like Daraz's cookies.
- **Connectable, not yet enabled:** `connectable_adapters` in `app/links/merchants.py` is Daraz and Cartup; the connection API, the session check and merchant names use it. `enabled_adapters` (link conversion, pickups, `/health`) is still Daraz alone, so `/health` does not list Cartup connections until ticket 03.
- **Saving** commits before the adapter asks the merchant, so no transaction stays open during the call.
- **Trouble while connecting** (Affise unreachable, a 5xx, an answer that names no account) refuses the key with a reason and leaves an earlier connection as it was.
- **API:** `PUT /api/connections/<merchant>` takes `{"credentials": "<text>"}`; `{"cookies": …}`, which the portal still sends, is accepted until ticket 04.
- **Wording:** `CredentialForm.paste` names what the operator pastes ("cookies", "API key"). The two connection-API messages use it: "Paste your API key first: Cartup isn't connected." and "Your saved cookies can't be read any more. Please connect again." (was "Please paste them again."). The conversion messages that say "cookies" are ticket 03's.
- **Not checked live:** the adapter's calls ran against the fake only. The real calls were made by hand from the dashboard on 2026-12-16 (see the spec); Test connection in the portal with the operator's key is the live check.
- Tests: `backend/tests/test_cartup_connection.py` (38) against `backend/tests/fake_affise.py`. Full suite passed (761); mypy and ruff clean.
