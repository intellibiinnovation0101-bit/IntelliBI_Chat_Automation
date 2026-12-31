# IntelliBI Chat (Phase 1)

One central, separate chat service (`chat.intellibi.internal`) for internal employee messaging. Phase 1 = one-to-one chat inside HRIntel:
search and history, sent / delivered / read ticks, online status, typing, unread counts, reconnect with catch-up, notification sound,
mute and Do Not Disturb. It is **off** everywhere until you switch it on.

## Pieces
| Piece | Where | What it does |
|---|---|---|
| Chat service | `chat_app/` | FastAPI + WebSocket, SQLite (WAL + full-text search) outside every web folder. Verifies a short-lived ticket; never mints one. |
| Identity additions | `IntelliBI_Identity_Automation/identity_app/identity` | `/api/chat/ticket` (90-second Ed25519 ticket for a live session) and `/api/chat/directory`. Dormant unless `chat_enabled: true`. |
| HRIntel | `hrintel/chat_glue.py`, `hrintel/ibi_chat.js`, `config/chat.json` | Serves the one shared window at `/ibi/chat.js` and relays the ticket. Off unless `config/chat.json` has `"enabled": true` and the IntelliBI sign-in is on. |
| Window | `chat_app/widget/` | `chat.js` + `chat.css` -> `ibi_chat.js` (run `build_widget.py`). Byte-identical in every portal. |

## How a message travels
Browser (signed in to HRIntel) -> HRIntel `/api/chat/ticket` -> Identity (checks the session and the person, signs a 90-second ticket) -> browser opens
`wss://chat.intellibi.internal/ws` and sends the ticket as its first frame -> the chat service verifies it with Identity's public key. Every 15 minutes
the browser renews the ticket; a person who is signed out, suspended or no longer eligible is dropped within about 30 seconds (sign-out notices) or
5 minutes (directory refresh). Messages carry per-conversation sequence numbers and the browser's own message id, so a retry after a lost
connection never creates a duplicate.

## Privacy and security rules built in
Message text is never written to a log or to the audit trail (the audit trail records who connected and administrative events, hash-chained so a removed row shows).
Only members of a conversation can read it. Search covers only your own conversations. 3-year retention with a nightly purge (search index included).
The window renders every message as plain text (no HTML, no links executed). Only pages from the portals in `allowed_origins` may open a connection.

## Switching on (when you decide to; nothing here is done for you)
1. Identity PC: `python tools/setup_chat_credentials.py --identity "<identity_app folder>"` (makes the chat client secret, adds only its hash to Identity's `clients.json`, writes Identity's PUBLIC key for the chat service; prints no secret).
2. Copy `chat_app/config.example.yaml` to `config.yaml`; make the certificate for `chat.intellibi.internal` with the same internal root certificate; give it its own office IP address and a forward on 443 exactly as Identity has (`setup_internal_url.ps1` pattern) - **not yet packaged, see Phase 1 hand-off**.
3. Identity `config.yaml`: `chat_enabled: true` (optional `chat_exclude: [test account IDs]`). Restart Identity.
4. HRIntel: copy `config/chat.example.json` to `config/chat.json`, set `"enabled": true`. Restart HRIntel.
5. Proof that a WebSocket passes the forward: set `probe_enabled: true`, restart the chat service, run `python tools/probe_websocket.py wss://chat.intellibi.internal/ws/probe --seconds 120` from a staff PC, then set it back to `false`.

## Tests
`cd chat_app && python -m pytest` (service rules, WebSocket protocol, browser test with two fictional people). `python tools/load_test.py --people 300 --seconds 25 --rate 1` (fictional people; no real data).

## Go-live kit

See `GO_LIVE.md` (installer, auto-start, internal address, certificate, switch-on, deploy scripts).
