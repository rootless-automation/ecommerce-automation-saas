# Sequence: listener connection

The operator connects their own Telegram account as the listener (ADR-0005), step by step in the portal: phone, login code, and the 2FA password if the account has one. They then choose which of the account's channels to listen to, how each is approved, and whether a protected channel's posts are copied (ADR-0013). Every request here carries the session cookie and CSRF token described in [sequence-auth.md](sequence-auth.md).

## Connect a Telegram account

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant Portal as Portal (React)
    participant API as Backend (FastAPI)
    participant Vault as Vault
    participant DB as PostgreSQL
    participant MT as Telegram (MTProto)
    participant L as Listener runtime

    Op->>Portal: Enter the phone number
    Portal->>API: POST /api/listener/login (phone)
    alt Not an international phone number
        API-->>Portal: 422 Enter a phone number in the international format
    else Phone accepted
        API->>MT: send_code(phone)
        MT-->>Op: Login code, in the Telegram app
        MT-->>API: phone_code_hash, half-logged-in session
        API->>Vault: seal(session)
        API->>DB: UPSERT listener_logins (phone, phone_code_hash, secret, step code, expires_at)
        API-->>Portal: 200 login step: code
    end

    Op->>Portal: Enter the code
    Portal->>API: POST /api/listener/login/code (code)
    API->>DB: SELECT listener_logins (not expired, step code)
    alt No login waiting for this step
        API-->>Portal: 409 Your login has expired or wasn't started
    else Login found
        API->>Vault: open(secret)
        API->>MT: sign_in_with_code
        alt Code refused
            MT-->>API: LoginRefused
            Note over API: The login is cancelled if it must start again
            API-->>Portal: 422 with Telegram's reason
        else Account has 2FA
            MT-->>API: PasswordNeeded, new session
            API->>DB: UPDATE listener_logins SET step password, secret
            API-->>Portal: 200 login step: password
            Op->>Portal: Enter the 2FA password
            Portal->>API: POST /api/listener/login/password (password)
            API->>MT: sign_in_with_password
            MT-->>API: SignedIn (session, account)
        else Signed in
            MT-->>API: SignedIn (session, account)
        end
    end

    Note over API,DB: _connect, once signed in by either path
    API->>DB: DELETE listener_logins
    API->>DB: Is this account another operator's listener, or their own login?
    alt Account taken
        API->>MT: log_out(new session)
        API-->>Portal: 409 This Telegram account belongs to another operator
    else Account free
        API->>Vault: seal(session)
        API->>DB: UPSERT listener_connections (secret, telegram_user_id, status active, connected_at)
        opt It replaced a session of a different account
            API->>MT: log_out(previous session)
        end
        API->>L: reload(user): stop any old client, start listening
        API-->>Portal: 200 status active, account name
    end
```

## Choose listened channels

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant Portal as Portal (React)
    participant API as Backend (FastAPI)
    participant DB as PostgreSQL
    participant L as Listener runtime
    participant MT as Telegram (MTProto)
    participant Jobs as Job queue

    Portal->>API: GET /api/listener/channels
    API->>DB: SELECT channels, master_channels (the operator's destination and master chat IDs)
    API->>L: client(user): the live client, or a brief connection
    L->>MT: list_dialogs
    MT-->>API: The account's channels and groups, each with whether it is protected
    API->>DB: SELECT listened_channels, refresh titles and the protected mark, switch off any the account has left
    opt A listened channel became protected, and its posts are not copied
        API->>Jobs: defer protected_channel_alert (operator chat)
    end
    API-->>Portal: 200 channels with listening, approval_mode, protected and copy_protected, and copy_available

    Op->>Portal: Switch listening on, set the approval mode, or switch Copy protected posts
    Portal->>API: PUT /api/listener/channels/{chat_id}
    alt Chat is one of the operator's destination channels, or their master channel
        API-->>Portal: 409 (listening there would pick up the bot's own posts)
    else Unknown chat
        API-->>Portal: 404
    else Switching on a chat the account has left
        API-->>Portal: 409
    else Switching copying on while the system owner has it off, or for a channel that is not protected
        API-->>Portal: 409
    else Allowed
        opt Listening is being switched on
            API->>MT: latest_message_id(chat)
            Note over API: Listening starts from here, with no backlog
        end
        API->>DB: INSERT listened_channels ON CONFLICT DO NOTHING, then UPDATE listening, approval_mode, copy_protected, protected, last_seen_message_id
        API->>L: refresh_channels(user): reload the in-memory chat set
        API-->>Portal: 200 the channel's settings
    end
```

## Notes

- Source: `backend/app/portal/listener.py`, `backend/app/listener/connection.py`, `backend/app/listener/channels.py`, `backend/app/listener/protected.py`, `backend/app/listener/runtime.py`, `backend/app/vault.py`.
- The session string gives full control of the account, so it is only ever stored sealed by the vault and never returned by the API. The sealed column is read only where the session is opened; a row read for its status carries none.
- A protected channel has "Restrict saving content" on, so its posts can't be forwarded. They are picked up only while the operator has switched "Copy protected posts" on for it and the system owner allows copying (`LISTENER_COPY_PROTECTED`, reported as `copy_available`). What the listener then does with a post is in [sequence-listening.md](sequence-listening.md).
- Telegram allows one live client per session, so every call made as the operator's account goes through the running listener's client when there is one.
- Errors common to every step, not drawn: 502 when Telegram cannot be reached, 503 when the server's Telegram app ID and hash or its encryption key are not set, and 409 when a session that Telegram ended needs a new login.
- Also not drawn: `DELETE /api/listener/login` cancels a login in progress, and `DELETE /api/listener` stops the listener, logs the session out and deletes the connection.
