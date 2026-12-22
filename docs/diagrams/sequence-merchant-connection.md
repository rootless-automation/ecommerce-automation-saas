# Sequence: merchant connection

The operator connects a merchant by pasting its credentials into the portal: for Daraz the cookies of their logged-in affiliate dashboard, for Cartup the API key from their Affise profile (ADR-0012). The backend seals them, and uses them only to call the merchant's link generator as that operator. The same three endpoints serve both merchants; `{merchant}` is `daraz` or `cartup`. Requests carry the session cookie and CSRF token described in [sequence-auth.md](sequence-auth.md).

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant Portal as Portal (React)
    participant API as Backend (FastAPI)
    participant Vault as Vault
    participant DB as PostgreSQL
    participant Merchant as Merchant (Daraz or Cartup)
    participant Jobs as Job queue

    Note over Op,Jobs: Save the credentials
    Op->>Portal: Paste the Cookie-Editor export (Daraz) or the API key (Cartup)
    Portal->>API: PUT /api/connections/{merchant} (what was pasted)
    API->>API: adapter.credentials_from(pasted)
    opt Cartup
        API->>Merchant: GET live offers with the API key
        Merchant-->>API: The account's one live offer: affiliate ID and offer ID
    end
    alt Not usable credentials (not cookies, not a key, key refused, no single live offer)
        API-->>Portal: 422 with the reason
    else Encryption key not set
        API-->>Portal: 503 The server can't store connections yet
    else Accepted
        API->>Vault: seal(credentials, bound to user and merchant)
        API->>DB: UPSERT merchant_connections (secret, status active, connected_at, expiry fields cleared)
        API->>DB: DELETE affiliate_link_cache for this merchant
        opt Listened posts were skipped while it was expired
            API->>DB: UPDATE merchant_connections SET skipped_while_expired 0 RETURNING the count
            API->>Jobs: defer skipped_while_expired_note
        end
        API-->>Portal: 200 status active (never the credentials)
    end

    Note over Op,Jobs: Test connection
    Op->>Portal: Press Test connection
    Portal->>API: POST /api/connections/{merchant}/test
    API->>DB: SELECT merchant_connections (status, digest of the secret)
    alt Not connected
        API-->>Portal: 409 Paste your cookies or API key first
    else Connected
        API->>Vault: open(secret)
        API->>Merchant: Link generator (the adapter's test product, operator's credentials)
        alt Affiliate link returned
            API->>DB: UPDATE merchant_connections SET status active, last_verified_at, expiry cleared
            API-->>Portal: 200 connection, affiliate_url
        else The merchant refuses the credentials
            API->>DB: UPDATE merchant_connections SET status expired, expired_at, last_error
            API->>DB: INSERT connection_expiries
            API->>Jobs: defer expiry_alert
            API-->>Portal: 200 connection expired, error
        else The merchant refuses the link or does not answer
            API->>DB: UPDATE merchant_connections SET last_error
            API-->>Portal: 200 connection, error
        end
    end

    Note over Op,Jobs: Disconnect
    Op->>Portal: Press Disconnect
    Portal->>API: DELETE /api/connections/{merchant}
    API->>DB: DELETE merchant_connections, DELETE affiliate_link_cache for this merchant
    API-->>Portal: 204
```

## Notes

- Source: `backend/app/portal/connections.py`, `backend/app/connections.py`, `backend/app/links/merchants.py`, `backend/app/links/daraz.py`, `backend/app/links/cookies.py`, `backend/app/links/cartup.py`, `backend/app/vault.py`, `portal/src/MerchantConnection.tsx`.
- What each merchant is asked: Daraz's dashboard for a link (`link-convert-v2.json`) and a session check; Affise's API for Cartup's live offers when the key is saved, a short tracking link for each conversion, and the account (`partner/me`) for the session check. Cartup's short-link call is the dashboard's own and not a documented partner call (ADR-0012).
- "Expired" means the merchant refused the credentials: Daraz asked to log in again, or Affise answered 401 or 403 to the key.
- Every write that records what a call to the merchant showed is conditional on `connected_at`, so credentials pasted during a call are never marked with what the old ones showed.
- When Daraz sets new cookies with an answer, they are merged into the stored credentials and sealed again, so the stored session stays the latest. A Cartup key does not change.
- The sealed secret is read from the database as seldom as possible: the process keeps each connection's secret as it last read or wrote it, still sealed, and compares the stored secret's digest before using it.
- Cached affiliate links are dropped on save and on disconnect, because new credentials may belong to a different affiliate account.
- An expiry is also found during link conversion ([sequence-forward-to-review.md](sequence-forward-to-review.md)) and by the periodic session check ([sequence-background-jobs.md](sequence-background-jobs.md)). All three end in the same `record_expired` and one alert.
- Simplified: `GET /api/connections/{merchant}` (read the status and the credential form) is not drawn, and an unknown merchant in the path answers 404 before anything else.
