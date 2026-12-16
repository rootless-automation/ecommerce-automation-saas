# 04 — Portal and docs

**What to build:** The portal lets the operator connect, test and disconnect Cartup beside Daraz, and the docs describe Cartup. See `../spec.md`.

**Status:** ready-for-agent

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
