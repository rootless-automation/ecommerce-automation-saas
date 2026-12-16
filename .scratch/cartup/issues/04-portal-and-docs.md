# 04 — Portal and docs

**What to build:** The portal lets the operator connect, test and disconnect Cartup beside Daraz, and the docs describe Cartup. See `../spec.md`.

**Status:** ready-for-human (built; the two checks below need the operator and a running portal)

**Blocked by:** 02, 03

## Decisions

- **Portal:** one connection card per merchant, from what the backend says about each (`portal/src/DarazConnection.tsx` is Daraz-only today). Cartup's asks for the API key, with where to find it: "Log in to cartup.affise.com, open API in the menu, and copy your API key." The key is typed into a field that hides it, and is never shown again.
- **Messages** that say "cookies" for every merchant (not connected, expired) name what that merchant needs.
- **`CONTEXT.md`:**
  - **Merchant connection:** the operator's access to a merchant's link generator, by a login session (Daraz) or an API key (Cartup).
  - **Link generator, Product key, Page link, Shop link:** the Cartup forms (`/product/<slug>`, `/sl-dpb/…`, `/shop/<name>`, short links on `cartup.trk2afse.com`).
- **ADR-0012:** Cartup connects with an Affise API key and the dashboard's own short-link endpoint. Why (no cookies, nothing to expire, the short links other affiliates publish); the risk (the endpoint is not a documented one and may change); what was rejected (a cookie session, the long tracking link, a silent fallback to it).
- **User manual:** connecting Cartup; what a Cartup link in a post becomes; what "Cartup refused the API key" means.
- **Model docs** (`docs/models/`): what a Cartup connection's credentials hold.

## Tests

- [ ] Portal: the Cartup card connects, shows the state, tests and disconnects; Daraz's card behaves as before.
- [ ] One real Cartup post forwarded through the bot with the operator's key: the short links land on the right pages.

## Comments

**2026-12-16 (implemented, branch `feature/14-cartup-integration`; not yet seen in a browser):**

- **Portal:** `portal/src/DarazConnection.tsx` became `portal/src/MerchantConnection.tsx`, one card per merchant (`merchant`, `name`), shown for Daraz and Cartup in `App.tsx`. Its wording comes from the backend's credential form, which now also says what is pasted (`paste`), the kind of field (`input`: `text` or `secret`) and its `placeholder`. Cartup's key goes into a one-line hidden field; Daraz's cookies stay in the text area.
- **Wording changes on Daraz's card:** "Stored encrypted, and never shown again." (was "…Saved cookies are never shown again."), "Reconnect below." under an expiry (was "Paste fresh cookies below to reconnect."; the merchant's own message above it says what to paste), and the description "Daraz links are converted with your own Daraz affiliate account."
- **API:** the portal sends `{"credentials": …}`. The backend still accepts `{"cookies": …}`, for a browser holding the earlier bundle.
- **Docs:** `CONTEXT.md` (Merchant connection, Link generator, Product key, Page link, Shop link), `docs/adr/0012-cartup-connects-with-an-api-key.md`, `docs/user-manual.md` (new section B4b and the Daraz-only sentences), `docs/models/merchant-connection.md` and `docs/models/README.md`.
- **Not done, and why:**
  - **The portal was not opened in a browser.** It type-checks and builds; logging in needs a Telegram login and the running stack. The two cards' layout and the hidden field are unseen.
  - **No real Cartup post has gone through the bot**, and the adapter has not called the real Affise: that needs the operator's key pasted into the portal.
- Backend: full suite passed (776); mypy and ruff clean. Portal: `npm run build` passed.

**2026-12-16 — where the key is.** The instructions said "open API in the menu". Checked in the operator's dashboard: that item opens Affise's API documentation. The key is under the profile (the account name, top right) → **Security** (`cartup.affise.com/v2/profile/api-key`): one read-only field, "API-key", with a **Regenerate API-key** button beside it. The credential form, the refusal and expiry messages, the user manual, the spec and ADR-0012 now say so.
