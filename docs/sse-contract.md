# SSE gateway contract

Source: a full read of `sse-gateway/` (owner-provided, not modified). Every statement below points at the file it comes from.

## 1. Runtime

| Item | Value | Source |
|---|---|---|
| Python | 3.14 (`python:3.14-slim`) | `Dockerfile`, `pyproject.toml` |
| Tooling | `uv sync --no-dev` from `pyproject.toml`, no lock file committed | `Dockerfile` |
| Server | `uvicorn main:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 65 --timeout-graceful-shutdown 15` | `Dockerfile` |
| User | non-root system user `gateway` | `Dockerfile` |
| Settings | `pydantic-settings` `BaseSettings`, env vars (case-insensitive) or `.env` | `settings.py` |
| Logging | stdlib logger `sse-gateway`, level ERROR, stdout, `%(asctime)s - %(levelname)s - %(name)s - %(message)s` | `utils/logger.py` |
| Health | `GET /health` returns `{"status": "ok", "connections": <int>}` | `routers/health_router.py` |

### Environment

| Var | Default | Meaning |
|---|---|---|
| `REDIS_URL` | required | Redis connection (pub/sub and revocation lookups) |
| `EVENT_CHANNEL` | `events` | the single pub/sub channel subscribed to |
| `PUBLIC_KEY_PATH` | `key/public_key.pem` | Ed25519 public key used to verify JWTs |
| `JWT_AUDIENCE` | `staff` | required `aud` claim |
| `STREAM_QUEUE_SIZE` | `100` | per-connection buffer; overflow closes the connection |
| `HEARTBEAT_INTERVAL` | `15.0` | seconds between `: heartbeat` comments |
| `CLIENT_RETRY_MS` | `3000` | sent once as `retry:` at stream start |

`.dockerignore` excludes `key/` and `*.pem`, so the image contains no public key. It must be mounted at runtime.

## 2. Client side: connecting

- Endpoint: **`GET /events`** (not `/sse`). nginx must map `/sse` to `/events` upstream.
- Authentication is **mandatory**: a cookie named `access_token` holding a JWT (`auth/dependencies.py`, `auth/jwt_decoder.py`):
  - header `alg = "EdDSA"`, `typ = "JWT"`, signature Ed25519 verified with the public key
  - `aud` must equal `JWT_AUDIENCE`
  - `exp` int, in the future; `iat` int; `sub` non-empty string
  - Redis key `auth:revoked:{sub}`: if present and `iat <= value`, the connection is rejected
- Failures return 401 with `{"detail": "Missing token" | "Invalid or expired token" | "Session revoked"}`.
- The connection identity is **`sub`** (`TokenPayload.public_id`). User-targeted events are routed by this value.
- The stream ends by itself at the token's `exp` (`sse/event_stream.py`).

## 3. Wire format to the client

`sse/sse_protocol.py`, `sse/event_stream.py`:

```
retry: 3000

event: <envelope.event>
data: {"event":"<envelope.event>","scope":"<envelope.scope>","meta":{...},"data":{...}}

: heartbeat

```

- `data` is the envelope minus `targets`, as compact JSON (`separators=(",", ":")`, `ensure_ascii=False`).
- There is no `id:` line, so `Last-Event-ID` resume is not possible. This matches the at-most-once model in design §7.
- Headers: `Cache-Control: no-cache, no-store, no-transform`, `Connection: keep-alive`, `X-Accel-Buffering: no`.

## 4. Producer side: publishing

- Transport: Redis **PUBLISH** on the single channel `EVENT_CHANNEL` (default `events`) (`message_broker/redis_subscriber.py`). There is no per-topic or per-user channel.
- Message body: a JSON string validated as `EventEntity` (`message_broker/event_entity.py`):

| Field | Type | Rule |
|---|---|---|
| `targets` | `list[str]` | at least 1 element. `"*"` anywhere in the list means broadcast to every connection. Otherwise each element is a JWT `sub`. |
| `event` | `str` | non-empty. Becomes the SSE `event:` name. |
| `scope` | `str` | **required**, any string, passed through untouched. Not used for routing. |
| `meta` | `dict` | optional, default `{}` |
| `data` | `dict` | optional, default `{}` |

- Invalid messages are logged and dropped. Dispatch errors are logged and dropped.
- Event name `auth.session_revoked` is **reserved**: besides delivering it, the gateway closes all streams of each target (`sse/event_dispatcher.py`). This system must never publish it.
- Delivery: at most once. Pub/sub drops messages while the gateway is disconnected. A slow client whose queue (100) fills is **disconnected**, not skipped.

## 5. Targeting and topics

| Question | Answer |
|---|---|
| One user | `targets: ["<sub>"]`. Every open connection of that `sub` receives it. |
| Everyone | `targets: ["*"]` |
| Topics / per-showtime subscription | **Not supported.** `scope` is informational only. Clients cannot subscribe to a subset. |

Per design §7 ("otherwise broadcast globally with `showtime_id` in the payload"), every client receives every showtime's `seats.*` events and filters by `data.showtime_id`.

## 6. Mapping of design §7 events

Common envelope rules for this system:

- `event` = design event type, for example `seats.held`.
- `meta` = `{"event_id": "<uuid>", "type": "<same as event>", "occurred_at": "<ISO-8601 UTC>", "version": <reservation version>}`.
- `scope` = `"showtime:<showtime_id>"` (informational, since the gateway ignores it).
- `data` = the payload from design §7.
- broadcast audience: `targets = ["*"]`. user audience: `targets = ["<user_id>"]`, where `user_id` must equal the JWT `sub` the client used to connect (see open question O1).

| Event | targets | data |
|---|---|---|
| `seats.held` | `["*"]` | `{showtime_id, seats: [{row, col}]}` |
| `seats.released` | `["*"]` | `{showtime_id, seats, reason: "expired" \| "cancelled"}` |
| `seats.sold` | `["*"]` | `{showtime_id, seats}` |
| `reservation.confirmed` | `["<user_id>"]` | `{reservation_id, showtime_id, seats, amount, expires_at}` |
| `reservation.payment_started` | `["<user_id>"]` | `{reservation_id, expires_at}` |
| `reservation.paid` | `["<user_id>"]` | `{reservation_id, payment_ref}` |
| `reservation.expired` | `["<user_id>"]` | `{reservation_id}` |
| `reservation.payment_failed` | `["<user_id>"]` | `{reservation_id, payment_ref, refund: {amount, reason}}` |

Example (as published to Redis):

```json
{"targets":["*"],"event":"seats.held","scope":"showtime:0193a1c2-...","meta":{"event_id":"6f1c...","type":"seats.held","occurred_at":"2026-11-27T10:00:00.123Z","version":1},"data":{"showtime_id":"0193a1c2-...","seats":[{"row":3,"col":7}]}}
```

Received by the client:

```
event: seats.held
data: {"event":"seats.held","scope":"showtime:0193a1c2-...","meta":{"event_id":"6f1c...","type":"seats.held","occurred_at":"2026-11-27T10:00:00.123Z","version":1},"data":{"showtime_id":"0193a1c2-...","seats":[{"row":3,"col":7}]}}
```

## 7. Open questions for the owner

- **O1. Identity mismatch.** Design §9 identifies users by an unverified `X-User-Id` header. The gateway only accepts a verified EdDSA JWT and routes by `sub`. For user-targeted events to arrive, `X-User-Id` must equal `sub`. Only the public key is in the repo, so neither tests nor the `curl -N` walkthrough can mint tokens accepted by `sse-gateway/key/public_key.pem`. Options: (a) the owner provides a dev private key, or (b) compose mounts a dev/test Ed25519 public key generated by a script in `scripts/` (with `PUBLIC_KEY_PATH`), and tests mint their own tokens. Both leave `sse-gateway/` untouched.
- **O2.** `JWT_AUDIENCE` defaults to `staff`. Which audience should this system use?
- **O3.** The stream closes at token `exp`, so a client reconnects with a fresh token. This fits the re-fetch rule in design §7.

## 8. What this system publishes (implemented)

Publishers: `ticket-service/reservation/infrastructure/redis/event_publisher.py` (and the payment-service copy from Phase 3). Each event is sent by a background task after the Hazelcast CAS that caused it succeeded. A Redis failure is logged and the event is dropped (design §11).

| Event | Published by | When | `meta.version` |
|---|---|---|---|
| `seats.held` | ticket-service | right after a successful reserve (not waiting for persistence) | 1 |
| `reservation.confirmed` | ticket-service | after the `reservation.created` persistence event was accepted by the ringbuffer | 1 |
| `seats.released` (`reason: "cancelled"`) | ticket-service | after cancel, listing only seats whose release CAS succeeded | version after the cancel transition |
| `seats.released` (`reason: "expired"`) | the actor that won the expire CAS (reaper replica, a read or cancel that observed the deadline, or payment-service) | listing only seats whose release CAS succeeded; omitted if none | version after the expire transition |
| `reservation.expired` | the expire CAS winner | after its seat releases | version after the expire transition |
| `seats.sold` / `seats.released` | the ticket-service repair sweep (D-018) | only for seats the repair itself changed | version of the repaired entry |

Verified by e2e `test_09_sse_audiences_for_hold_confirm_and_expiry`. Alice and Bob both receive `seats.held` and `seats.released`. Only Alice receives `reservation.confirmed` and `reservation.expired`. Bob receives no `reservation.*` event.

Example as received by a client (captured through nginx with `curl -N -b "access_token=$(./scripts/mint-dev-token.sh alice)" localhost:8080/sse`, then a reserve by alice):

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a21c70-734a-73e6-96f1-cd18493ea3b8","meta":{"event_id":"01a21c70-8030-725a-8bec-1acc4fcfecc8","type":"seats.held","occurred_at":"2026-11-27T09:57:44.624Z","version":1},"data":{"showtime_id":"01a21c70-734a-73e6-96f1-cd18493ea3b8","seats":[{"row":1,"col":1},{"row":1,"col":2}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a21c70-734a-73e6-96f1-cd18493ea3b8","meta":{"event_id":"01a21c70-8032-71db-bc33-85ce54fcdc44","type":"reservation.confirmed","occurred_at":"2026-11-27T09:57:44.626Z","version":1},"data":{"reservation_id":"01a21c70-8029-762e-b2d8-6a5667a3c592","showtime_id":"01a21c70-734a-73e6-96f1-cd18493ea3b8","seats":[{"row":1,"col":1},{"row":1,"col":2}],"amount":1800000,"expires_at":"2026-11-27T10:02:44.617Z"}}
```

### Published by payment-service (Phase 3)

| Event | When | `meta.version` |
|---|---|---|
| `reservation.payment_started` (user) | the `held → paying` CAS winner | 2 on the normal path |
| `seats.sold` (broadcast) | after `held → sold` or `paying → sold` (design §5.8 step 3), listing only seats whose sell CAS succeeded | version after the sale |
| `reservation.paid` (user) | after `held → sold` or `paying → sold` | version after the sale |
| `seats.released` (`reason: "expired"`) | after a late complete (`held` or `paying` → `expired` with a refund), or a start that expired a due hold | version after the expiry |
| `reservation.payment_failed` (user) | once per refunded `payment_ref`: a late complete, a new ref for an ended reservation (D-021), or a new ref for a sold reservation (D-036). `data.payment_ref` names the ref | version after the refund was recorded |
| `reservation.expired` (user) | when a start found a due reservation and expired it | version after the expiry |

Verified by e2e `test_09_sse_audiences_for_payment_events`: only Alice receives `payment_started`, `paid` and `payment_failed`, both users receive `seats.sold`, and Bob receives no `reservation.*` event.

### No duplicates from racing actors (Phase 8, R-31)

Up to Phase 7, two actors that wrote byte-identical entries in the same millisecond (for example, three reapers expiring the same batch) could all treat the CAS as won and each publish the same `reservation.*` event. Since Phase 8, every write carries the writer's `actor` and a fresh `nonce` (design §3.4), so exactly one actor wins each transition and exactly one actor publishes its events. Measured in a mass expiry: see `docs/risks.md` R-31.

Delivery is still at most once (Redis pub/sub), and clients still ignore events whose `meta.version` is lower than what they have.
