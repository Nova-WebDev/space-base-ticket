# Design — Cinema Ticket Sale, Space-Based

This document is the source of truth. Code follows it. If code and this document disagree, the code is wrong unless the owner approved a change here.

## 1. Components

| Component | Instances | Role |
|---|---|---|
| `nginx` | 1 | Single entry point. Routes `/api/tickets`, `/api/payments`, `/api/admin` and `/sse`. |
| `ticket-service` | 3 replicas | Seat map reads (near cache), reservations, cancel, reaper. The hot path. |
| `payment-service` | 1 (scalable) | Payment start (one-time extension) and payment completion (fake gateway). |
| `worker` | 1 | Admin API (create/edit showtimes), sale loader, persistence consumer (ringbuffer to Postgres). |
| `hazelcast` | 3 members | The space. Backup count 1, so losing any one member loses nothing. |
| `redis` | 1 | Pub/sub transport to sse-gateway. |
| `sse-gateway` | 1 | Owner-provided. Subscribes to Redis and pushes events to clients. |
| `postgres` | 1 | Durable copy. Never read or written on the ticket-service request path. |

## 2. What "no I/O on the hot path" means, precisely

- **Seat map read:** served from near cache. In steady state it makes zero network calls.
- **Reserve / cancel / payment:** one round trip to a Hazelcast member per atomic operation, sub-millisecond on a LAN. This is in-memory compute on the owning partition, not database I/O. It cannot be removed, because it is what guarantees no double booking.
- **Postgres, Redis and the ringbuffer:** never awaited before the HTTP response. They are scheduled as background tasks after the atomic operations succeed.

The benchmark (§15) must show these properties with numbers.

## 3. Hazelcast data contract

All three Python services depend on this contract. Change it only through this document.

### 3.1 Seat keys and partitioning

- seat key: `"{showtime_id}:{row}-{col}"` as a plain `str`, for example `"0193a1c2-...:3-7"`
- `row` and `col` are 1-based integers.

Seats of one showtime are spread over many partitions by the default hash. The Python client ignores the `@` partition-aware convention for map keys (see `docs/hazelcast-client-notes.md` §7, C1), so no co-location is attempted. Correctness does not depend on co-location: every seat is changed only by its own CAS, seats are acquired in sorted order, and a failed reservation rolls back (§5.3).

All clients are created with `default_int_type="LONG"`, otherwise predicate arguments above 2^31 (epoch milliseconds) fail to serialize.

### 3.2 Maps

| Map | Key | Value | Near cache | Notes |
|---|---|---|---|---|
| `showtimes` | `showtime_id` | HazelcastJsonValue `ShowtimeEntry` | yes, in ticket-service | Changes rarely: LOADING to OPEN. |
| `seats` | seat key | plain string: `"A"`, a reservation id, or `"S"` | yes, in ticket-service | No TTL, no eviction. |
| `reservations` | `reservation_id` | HazelcastJsonValue `ReservationEntry` | **no** | Indexed on `status` and `expires_at`. |

### 3.3 Ringbuffer

| Ringbuffer | Item | Config |
|---|---|---|
| `persistence-events` | JSON string `PersistenceEvent` | capacity 440000, backup 1, time-to-live 600 s, overflow policy FAIL |

Sizing (owner decision R-30, measured in Phase 6):

- The mean serialized `PersistenceEvent` is **422.1 bytes** (13,930 real events: created 417.0, cancelled 428.3, payment_started 429.3, sold 523.3; max 528).
- One stored item costs **485–495 bytes of member heap** (150,000 items measured with `GC.run` + `GC.heap_info`: +72,560 KiB on the primary member, +70,982 KiB on the backup member).
- Member heap is 1 GiB (`-Xmx1g`). A member holds at most one copy (primary or backup). The budget is **25 % of the heap = 268,435,456 bytes**.
- The capacity is sized for the largest event (528 + 73 bytes overhead ≈ 601 bytes): 268,435,456 / 601 ≈ 446,600, rounded down to **440,000**. That is 264 MB (24.6 %) in the worst case, and 218 MB (20.3 %) at the measured average.
- The **maximum sustained event rate** is 440,000 / 600 s ≈ **733 events/s**. A reservation writes 2–3 events (created, payment_started, then a terminal event), so the sustained sale rate is roughly 250–370 reservations/s. Above it, `add` returns −1, the outbox retries with backoff, and the request path is unaffected (§5.10).

### 3.4 Value schemas

`ShowtimeEntry`:
```json
{"id": "uuid", "title": "str", "hall": "str", "rows": 10, "cols": 12, "price": 1500000, "status": "loading|open", "opened_at": 1764230400000}
```

Seat value:
- `"A"`: available
- `"<reservation_id>"`: held by that reservation (status `held` or `paying`, or a terminal status not yet settled)
- `"S"`: sold, permanently

`ReservationEntry`:
```json
{
  "id": "uuid",
  "showtime_id": "uuid",
  "user_id": "str",
  "seats": [[3, 7], [3, 8]],
  "amount": 3000000,
  "status": "held|paying|sold|expired|cancelled",
  "expires_at": 1764230700000,
  "settled": false,
  "payments": [],
  "version": 1,
  "created_at": 1764230400000,
  "updated_at": 1764230400000,
  "actor": "ticket-service:01a220d1-...",
  "nonce": "01a220d1-..."
}
```

`payments` is a list, in arrival order, of `{"ref": "str", "result": "paid|refunded", "reason": "str|null", "recorded_at": epoch_ms}`. Every incoming `payment_ref` appears exactly once: at most one entry is `paid`, and every other ref is `refunded` with a reason (owner decision R-17). The list grows only by CAS.

`seats` are always stored sorted ascending by `(row, col)`.

`actor` and `nonce` identify the write (owner decision R-31, Phase 8). `actor` is a unique id per process, generated at startup (`"<service>:<uuid>"`). `nonce` is a fresh uuid for **every** write: create, transition, settle and recorded refund. Two actors therefore never write byte-identical entries, even for the same transition in the same millisecond. The consumer ignores both fields.

### 3.5 Member configuration (`hazelcast/hazelcast.yaml`)

- cluster name from env
- backup count 1 on all maps and the ringbuffer
- no TTL, no max-idle, no eviction on the three maps
- `reservations` indexes: `status` (HASH) and `expires_at` (SORTED)
- invalidation batching: set `hazelcast.map.invalidation.batch.enabled=false`, or set batch frequency to 1 s. Phase 0 must verify which property names apply to the pinned version. With default batching, near-cache staleness can reach seconds, which breaks the realtime seat map.
- pin the Hazelcast image version and confirm it is compatible with the pinned Python client

### 3.6 Client near cache (ticket-service only)

- maps: `showtimes`, `seats`
- `invalidate_on_change = true`
- in-memory format OBJECT
- eviction LRU, max size ≥ total seats of all open showtimes (configurable)
- client-side `time_to_live = NEAR_CACHE_TTL_SECONDS` (default 10). This is a near-cache setting in the client, not a member-side map TTL. It bounds how long a stale entry can survive if an invalidation event is lost, for example while a member fails; the client has no repairing mechanism (`docs/hazelcast-client-notes.md` §6).
- env `NEAR_CACHE_ENABLED` (default true) switches it off for the benchmark comparison
- **single-flight:** with the near cache on, concurrent seat-map reads of the same showtime on one replica share one in-flight read (owner decision R-13). A request that joins an in-flight read gets a view started at most one read duration before it arrived. That is still a view (§5.2), never a decision.
- **never call `get_all` on a near-cached map**: it does not populate the near cache, and it raises `ValueError` as soon as any requested key is already near-cached (client bug, `docs/hazelcast-client-notes.md` §7, C2). With the near cache on, the seat map is built from per-key `get` calls run with `asyncio.gather`. With it off, the seat map uses one `get_all` to the members.

## 4. Reservation state machine

```mermaid
stateDiagram-v2
  [*] --> held: reserve
  held --> paying: payment start (only once)
  held --> sold: payment complete, now < expires_at
  held --> cancelled: cancel
  held --> expired: now >= expires_at
  paying --> sold: payment complete, now < expires_at
  paying --> expired: now >= expires_at (reaper, or a late payment complete)
  sold --> [*]
  expired --> [*]
  cancelled --> [*]
```

Every transition is a single `replace_if_same(reservation_id, old_entry, new_entry)` on `reservations`. The new entry has `version + 1` and a fresh `updated_at`. If two actors race, exactly one wins. The loser re-reads and returns based on the winner's result.

| From | To | Actor | Guard | Effect on seats after winning | Side effects (background) |
|---|---|---|---|---|---|
| — | held | ticket-service | showtime open, all seats acquired | — | persist, SSE `seats.held`, SSE `reservation.confirmed` |
| held | paying | payment-service | `now < expires_at` | none | `expires_at += PAYMENT_EXTENSION_SECONDS`, persist, SSE `reservation.payment_started` |
| held | cancelled | ticket-service | owner | release each seat | persist, SSE `seats.released(cancelled)` |
| held, paying | expired | ticket-service reaper or payment-service | `now >= expires_at` | release each seat | persist, SSE `seats.released(expired)`, SSE `reservation.expired` |
| held, paying | sold | payment-service | `now < expires_at` | each seat becomes `"S"` | persist, SSE `seats.sold`, SSE `reservation.paid` |
| held, paying | expired + a `refunded` payment | payment-service (late complete) | `now >= expires_at` | release each seat | persist, SSE `seats.released(expired)`, SSE `reservation.payment_failed` |
| sold, expired, cancelled | same status + a `refunded` payment | payment-service (a new `payment_ref` for an ended reservation) | the ref is not yet recorded | none | persist, SSE `reservation.payment_failed` |

"Release a seat" means `replace_if_same(seat_key, reservation_id, "A")`. "Sell a seat" means `replace_if_same(seat_key, reservation_id, "S")`. Both are idempotent: a second attempt fails harmlessly because the value is no longer the reservation id.

After all seat effects of a terminal transition succeed, a final CAS sets `settled = true`.

**A CAS that reports `False` is re-checked (owner decision R-29).** During a member failover, Hazelcast can re-invoke an operation on the member side, so a CAS that was already applied can report `False` to the actor that applied it.

- **Reservation CAS:** on `False`, the actor re-reads the entry. If the stored bytes equal the entry this actor wrote, it treats the CAS as won and runs the seat effects and events.
- **Seat acquire (§5.3):** on `False`, the actor issues `replace_if_same(seat_key, reservation_id, reservation_id)`, a no-op CAS evaluated on the owning member. If that returns `True`, the seat is held by this reservation and the reserve continues.
- **Release and sell** results are not re-checked. A re-check of a sell would need a CAS expecting `"S"`, which I2 forbids. A release or sell that reports `False` after it was applied only drops that seat from the actor's `seats.*` event.

**Exactly one winner (owner decision R-31, Phase 8).** Every write carries the writer's `actor` and a fresh `nonce` (§3.4), so the bytes written by two actors always differ. Of two actors racing on the same expected entry, the member accepts exactly one CAS. The loser's re-check (above) finds bytes that are not its own, so it loses and re-reads. Only the winner runs the seat effects, persists and publishes. The re-check still recognises this actor's own write when a member applied it twice.

### 4.1 Why payment start cannot extend twice

The extension happens only in the `held → paying` transition. A second start call reads `paying`, does no CAS, and returns the current `expires_at`. Five concurrent start calls produce exactly one CAS winner, one extension and one `reservation.payment_started`, and all five responses contain the same `expires_at`, even when they land in the same millisecond (§4, exactly one winner).

## 5. Algorithms

### 5.1 Create and load a showtime (worker)

1. `POST /api/admin/showtimes` inserts into Postgres with status `scheduled`.
2. The loader loop runs every `LOADER_INTERVAL_MS`. It selects showtimes where `status in (scheduled, loading)` and `sale_opens_at <= now()`.
3. For each one:
   1. If `showtimes[id]` is `open` in Hazelcast, only fix Postgres status to `open` and stop.
   2. Otherwise:
      1. `put(showtimes[id], status=loading)`
      2. Postgres status becomes `loading`.
      3. `put_all` every seat key with value `"A"`, in chunks of 1000.
      4. `replace_if_same(showtimes[id], loading_entry, open_entry)`
      5. Postgres status becomes `open`.
4. Re-running after a crash at any step is safe. No reservation can exist before the status is `open`, so overwriting seats with `"A"` while status is `loading` cannot destroy a hold.

### 5.2 Seat map (ticket-service, near cache)

1. `showtimes.get(id)` (near cache). Missing gives 404 `SHOWTIME_NOT_FOUND`. `loading` gives 409 `SALE_NOT_OPEN`.
2. Build all seat keys from `rows × cols`. With the near cache on, read them with one `seats.get(key)` per key run concurrently with `asyncio.gather` (served from the near cache). With the near cache off, read them with one `seats.get_all(keys)`.
3. Map each value: `"A"` becomes `available`, `"S"` becomes `sold`, anything else becomes `held`, and a missing key becomes `unavailable`.

This response is a view. It may be a few milliseconds stale. It never decides anything.

### 5.3 Reserve (ticket-service)

Input: `showtime_id`, `user_id` (header), `seats` (list of `{row, col}`).

1. Validate: 1 ≤ count ≤ `MAX_SEATS_PER_RESERVATION`, no duplicates, each seat inside `rows × cols`. Errors: 400 `INVALID_SEATS`.
2. `showtimes.get` (near cache; reading here is safe because a stale `open` is harmless, since seats are still CAS-protected). Not open gives 409 `SALE_NOT_OPEN`.
3. Sort seats ascending by `(row, col)`.
4. Generate `reservation_id`. Compute `expires_at = now + HOLD_SECONDS`.
5. `reservations.put(id, held_entry)`. This is written **before** any seat, so a crash after this point leaves an entry the reaper will clean up. Orphaned seats are impossible.
6. For each seat in sorted order: `replace_if_same(seat_key, "A", reservation_id)`. If it returns `False`, check ownership with `replace_if_same(seat_key, reservation_id, reservation_id)`; if that is `True`, the seat is held by this reservation (an acquire applied twice during a failover), so continue.
   - Sorted order means two overlapping requests collide on the same first contested seat. One wins; neither gets stuck holding half of the other's seats.
7. If any seat fails:
   1. Release every seat attempted, including the one whose acquire returned `False` or raised (`replace_if_same(seat_key, reservation_id, "A")`, a no-op if another reservation holds it). Each release is tried independently.
   2. `remove_if_same(reservations[id], held_entry)`, but only if every release returned without error. Otherwise the `held` entry stays, and the reaper expires it and releases what is left.
   3. Return 409 `SEATS_UNAVAILABLE` with `details.seat = {row, col}` (the first seat that failed).
   4. Publish nothing and persist nothing.
8. On success, return **202** with `status: "pending"`, then schedule a background task:
   1. Add a `reservation.created` event to the ringbuffer, retrying with backoff 1 s, 2 s, 4 s, 8 s, 16 s, then 30 s capped.
   2. Publish SSE `seats.held` (broadcast) immediately, without waiting for step 1.
   3. After step 1 succeeds, publish SSE `reservation.confirmed` (to the user).

**Meaning of the two signals:**
- **202 pending:** the seats are locked to you in the space. Nobody else can take them.
- **SSE `reservation.confirmed`:** the hold is also recorded durably on its way to Postgres. Ready to pay.
- Payment start is allowed as soon as the reservation is `held`. The client should wait for `reservation.confirmed`, or poll `GET /reservations/{id}` (§9).

### 5.4 Get reservation (ticket-service)

`reservations.get(id)` goes directly to the member (no near cache). Only the owner can read it. Anyone else gets 404, so existence does not leak. The response includes the current state machine state and `expires_at`.

### 5.5 Cancel (ticket-service)

Allowed only from `held` (not `paying`) and only by the owner. CAS to `cancelled`, release the seats, set `settled = true`, then in the background persist and publish `seats.released` with reason `cancelled`.

### 5.6 Reaper (each ticket-service replica)

Every `REAPER_INTERVAL_MS`, plus random jitter up to 20 %:

1. **Expire:** a predicate query on `reservations`: `status in (held, paying) AND expires_at <= now`. For each match, CAS to `expired` (one winner across the three replicas and the payment service). The winner releases seats and sets `settled`. In the background: persist, `seats.released(expired)` listing only the seats whose release CAS succeeded, and `reservation.expired`.
2. **Repair:** a predicate query: `settled = false AND status in (sold, expired, cancelled) AND updated_at <= now - SETTLE_GRACE_MS`. Re-apply the seat effect (sell or release) and set `settled`. This covers a process crash between the state CAS and the seat effects.
3. **Retention:** a predicate query: `settled = true AND status in (sold, expired, cancelled) AND updated_at <= now - RESERVATION_RETENTION_SECONDS`. `remove_if_same`. Postgres keeps history. Hazelcast keeps only what is live.

SSE is published only by the actor whose seat CAS succeeded, so three reapers never produce duplicate events.

### 5.7 Payment start (payment-service)

1. `reservations.get(id)`: missing gives 404; not the owner gives 404.
2. `paying` returns 200 with the current entry (idempotent, no extension).
3. `sold` gives 409 `ALREADY_PAID`. `expired` or `cancelled` gives 409 `RESERVATION_NOT_ACTIVE`.
4. `held` with `now >= expires_at` triggers the expire transition (as in the reaper), then 409 `RESERVATION_EXPIRED`.
5. `held` with `now < expires_at`: CAS to `paying` with `expires_at + PAYMENT_EXTENSION_SECONDS`. If the CAS is lost, re-read and go back to step 2.
6. Return 200 with `expires_at`, `amount`, and `status: "paying"`.

### 5.8 Payment complete (payment-service, fake gateway)

The request means "the gateway says the money was taken". Input: `payment_ref`. Every `payment_ref` is recorded exactly once (owner decisions R-17 and R-18). `/start` is only the one-time extension and is not required.

1. Read the reservation. Missing or not the owner gives 404.
2. If `payment_ref` is already in `payments`, replay the stored outcome: `paid` gives 200; `refunded` gives the same 409 as the first time (`ALREADY_PAID` or `PAYMENT_TOO_LATE` with its refund block). Idempotent; nothing is written.
3. `held` or `paying` with `now < expires_at`: CAS to `sold`, appending `{ref, paid, null}`. Then sell each seat, set `settled`, and in the background persist, `seats.sold` and `reservation.paid`. Return 200.
4. `held` or `paying` with `now >= expires_at`: CAS to `expired`, appending `{ref, refunded, "hold expired before payment completed"}`. Release the seats, set `settled`, then in the background persist, `seats.released(expired)` and `reservation.payment_failed`. Return 409 `PAYMENT_TOO_LATE` with a refund block.
5. `expired` or `cancelled` (a new ref): CAS that appends `{ref, refunded, "reservation was not active when payment arrived"}`, keeping `settled`. In the background, persist and `reservation.payment_failed`. Return 409 `PAYMENT_TOO_LATE`. A second ref after a refund therefore gets its own refund record and its own event.
6. `sold` with a new ref: CAS that appends `{ref, refunded, "reservation was already paid with another payment"}`. In the background, persist and `reservation.payment_failed`. Return 409 `ALREADY_PAID` with `details.payment_ref` and `details.refund`.
7. A lost CAS in steps 3–6 (after the §4 re-check) means re-read and re-evaluate from step 2. Whichever transition won is authoritative.

### 5.9 Persistence consumer (worker)

1. On startup, read `last_sequence` from Postgres table `consumer_offsets`.
2. Loop: `read_many(last_sequence + 1, min=1, max=500)` on the ringbuffer.
3. If the head sequence is greater than `last_sequence + 1`, items expired unread. Log at ERROR level with the gap size and continue from the head.
4. Apply the batch in **one** Postgres transaction:
   - upsert `reservations` only where `incoming.version > stored.version`, which makes out-of-order delivery and duplicates safe
   - `sold` events insert into `sold_seats`
   - every entry of the snapshot's `payments` is inserted into `payments` keyed by `payment_ref`. An existing row with the same `(reservation_id, result, reason)` is a duplicate and is ignored. A different row (the same ref on another reservation, or another result) is recorded in `invariant_violations` as `payment_conflict`.
   - update `consumer_offsets.last_sequence`
5. If the transaction fails, retry the same batch with the backoff schedule. Do not advance.
6. A unique violation on `sold_seats` means a double sale. Log it at CRITICAL level, record it in table `invariant_violations` and continue. This must never happen. The table is the alarm.

### 5.10 Background task caps (ticket-service, payment-service)

Each process keeps **two independent budgets** (owner decision, Phase 7):
- at most `MAX_PENDING_PERSISTENCE_TASKS` pending persistence tasks (ringbuffer adds, including the `reservation.confirmed` publish that follows a successful add);
- at most `MAX_PENDING_SSE_TASKS` pending SSE publishes.

When a budget is full, a new task of that kind is **dropped**: it is not started, an ERROR line is logged, and that kind's `dropped` counter increments (`GET /stats/tasks`, internal). The request is never blocked or failed. Tasks already pending keep retrying.

A full ringbuffer therefore fills only the persistence budget. SSE keeps flowing (integration `test_full_ringbuffer`: 200 of 200 and then 20 of 20 `seats.held` were published while 170 persistence tasks were dropped).

Consequence of a full persistence budget: new transitions are not persisted by their actor, and their `reservation.confirmed` is not sent. The space is unaffected. A later transition of the same reservation persists a full snapshot (version-guarded), so Postgres catches up for reservations that change again. A reservation whose last transition was dropped stays at its previous state in Postgres (R-32).

## 6. No-double-booking invariants

- **I1.** A seat value is changed only by `replace_if_same` with an exact expected value. A seat is therefore held by at most one reservation at any instant.
- **I2.** `"S"` is never replaced. Nothing in the code issues a CAS with `"S"` as the expected value.
- **I3.** A reservation's state changes only by CAS on its entry. Terminal states are never left. `sold` and `expired` are mutually exclusive, because both transitions expect the same prior entry.
- **I4.** Seat effects run only after the corresponding state CAS is won, and they expect the reservation id. A released seat can never become sold, and a sold seat can never be released.
- **I5.** Expiry correctness does not depend on the reaper running. Any actor that observes `now >= expires_at` performs the expire transition itself.
- **I6.** Clock skew between containers shifts deadlines by the skew amount. It cannot cause double booking, because conflicts are resolved by CAS, not by time. All containers run on one host and share a clock. For multi-host deployments, NTP is required (documented, not implemented).

## 7. SSE events

Claude Code must first read `sse-gateway/` and document its contract in `docs/sse-contract.md`, covering channel names, the envelope, and how it targets a single user versus everyone. The events below are mapped onto that contract.

**Audience:**
- **broadcast:** every connected client. If the gateway supports topics, scope to the showtime topic. Otherwise broadcast globally with `showtime_id` in the payload.
- **user:** only the reservation owner.

| Event | Audience | Payload |
|---|---|---|
| `seats.held` | broadcast | `{showtime_id, seats: [{row, col}]}` |
| `seats.released` | broadcast | `{showtime_id, seats, reason: "expired" \| "cancelled"}` |
| `seats.sold` | broadcast | `{showtime_id, seats}` |
| `reservation.confirmed` | user | `{reservation_id, showtime_id, seats, amount, expires_at}` |
| `reservation.payment_started` | user | `{reservation_id, expires_at}` |
| `reservation.paid` | user | `{reservation_id, payment_ref}` |
| `reservation.expired` | user | `{reservation_id}` |
| `reservation.payment_failed` | user | `{reservation_id, payment_ref, refund: {amount, reason}}` |

Every event carries `event_id` (uuid), `type`, `occurred_at` (ISO UTC) and `version` (the reservation version, so clients can drop stale events).

Delivery is at most once (Redis pub/sub). Clients that reconnect must re-fetch the seat map and their reservation. `docs/client-flow.md` must say this explicitly.

## 8. Persistence events and Postgres schema

`PersistenceEvent`: `{event_id, type, reservation: <ReservationEntry snapshot>, occurred_at}`, where `type` is one of `reservation.created`, `reservation.payment_started`, `reservation.sold`, `reservation.expired`, `reservation.cancelled`.

Postgres (migrations are owned by the worker, using Alembic):

```
showtimes(id uuid pk, title text, hall text, rows smallint, cols smallint, price bigint,
          sale_opens_at timestamptz, status text check in (scheduled, loading, open),
          created_at timestamptz, updated_at timestamptz)

reservations(id uuid pk, showtime_id uuid fk, user_id text, seats jsonb, amount bigint,
             status text, expires_at timestamptz, version int, created_at timestamptz, updated_at timestamptz)

sold_seats(showtime_id uuid, row smallint, col smallint, reservation_id uuid, sold_at timestamptz,
           primary key (showtime_id, row, col))

payments(payment_ref text pk, reservation_id uuid (indexed), result text check in (paid, refunded),
         reason text null, amount bigint, created_at timestamptz)

consumer_offsets(name text pk, last_sequence bigint)

invariant_violations(id bigserial pk, kind text, payload jsonb, created_at timestamptz)
```

The `postgres/` folder holds the image configuration and init scripts (database/user creation). Schema comes from worker migrations only.

## 9. HTTP API

All routes go through nginx. The user is identified by the `X-User-Id` header (required on user routes; missing gives 401 `USER_REQUIRED`). See `docs/auth.md`.

### Admin (worker): `/api/admin`

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| POST | `/showtimes` | `{title, hall, rows, cols, price, sale_opens_at}` | 201 showtime | 400 `INVALID_SHOWTIME` |
| GET | `/showtimes/{id}` | — | 200 showtime with Postgres status and Hazelcast status | 404 |
| PATCH | `/showtimes/{id}` | `{sale_opens_at}` | 200 | 404, 409 `SHOWTIME_ALREADY_LOADING` |

Validation: rows and cols from 1 to 50, `price > 0`, `sale_opens_at` timezone-aware.

### Tickets (ticket-service): `/api/tickets`

| Method | Path | Success | Errors |
|---|---|---|---|
| GET | `/showtimes/{id}/seats` | 200 `{showtime_id, title, hall, rows, cols, price, seats: [{row, col, state}]}` | 404, 409 `SALE_NOT_OPEN` |
| POST | `/showtimes/{id}/reservations` body `{seats: [{row, col}]}` | 202 `{reservation_id, status: "pending", seats, amount, expires_at}` | 400 `INVALID_SEATS`, 401, 404, 409 `SALE_NOT_OPEN`, 409 `SEATS_UNAVAILABLE` |
| GET | `/reservations/{id}` | 200 `{reservation_id, showtime_id, seats, amount, status, expires_at, payments}` | 401, 404 |
| DELETE | `/reservations/{id}` | 200 `{status: "cancelled"}` | 401, 404, 409 `RESERVATION_NOT_CANCELLABLE` |

### Payments (payment-service): `/api/payments`

| Method | Path | Success | Errors |
|---|---|---|---|
| POST | `/reservations/{id}/start` | 200 `{reservation_id, status: "paying", amount, expires_at}` | 401, 404, 409 `RESERVATION_EXPIRED`, `RESERVATION_NOT_ACTIVE`, `ALREADY_PAID` |
| POST | `/reservations/{id}/complete` body `{payment_ref}` | 200 `{reservation_id, status: "paid", payment_ref}` | 401, 404, 409 `ALREADY_PAID` (with `details.refund` when a new ref was refunded), `PAYMENT_TOO_LATE` with `details.refund = {amount, reason}` |

`docs/api.md` must contain a full JSON example for every success and error case above.

### SSE: `/sse`

Proxied to sse-gateway `GET /events` with buffering off, `proxy_read_timeout` ≥ 1 h, and HTTP/1.1 with keep-alive.

The gateway requires a cookie `access_token` holding an EdDSA (Ed25519) JWT with `aud = "cinema"`, `sub`, `iat` and `exp`. The JWT `sub` must equal the `X-User-Id` the same user sends to the API, because user-targeted events are routed by `sub`. In development and tests, `scripts/gen-dev-keys.sh` creates a keypair in the gitignored `.dev-keys/` folder; the public key is mounted into sse-gateway through `PUBLIC_KEY_PATH`, and tests and `docs/client-flow.md` mint tokens with the private key. See `docs/auth.md` and `docs/sse-contract.md`.

nginx is published on host port **8080**.

## 10. Client flow (summary; `docs/client-flow.md` is the full version)

1. Open the SSE connection.
2. `GET /seats` and render the map.
3. Apply `seats.*` events to the map as they arrive.
4. `POST /reservations` returns 202 pending. Wait for `reservation.confirmed`, or poll `GET /reservations/{id}`.
5. Optionally `POST /start`, which extends the deadline once. Show a countdown.
6. Gateway returns, then `POST /complete`. This returns either 200 paid or 409 too late with a refund block.
7. On SSE reconnect, re-fetch the seat map and the reservation.

## 11. Failure scenarios

| Scenario | Outcome |
|---|---|
| 1 of 3 Hazelcast members dies | Backups promote. No data lost. Requests in flight may retry inside the client. |
| All 3 members die | Live holds are lost. Postgres has everything up to the last consumed ringbuffer item. Recovery from Postgres is out of scope (§13). |
| ticket-service replica crashes mid-reserve | The reservation entry exists, so the reaper expires it and releases any acquired seats. |
| Crash between state CAS and seat effects | Repair sweep (§5.6 step 2). |
| Worker down | Holds and payments keep working. Postgres lags. The ringbuffer keeps items for 1 h. |
| Redis down | SSE stops. Selling and paying are unaffected. The background publish logs and drops. Tested (e2e `test_07_redis_outage`). |
| Ringbuffer full | `add` returns −1 and the outbox retries with backoff. Requests are unaffected. Persistence tasks are capped separately from SSE tasks (§5.10), so SSE keeps flowing. Tested (integration `test_full_ringbuffer`). |
| Payment complete arrives exactly at the deadline | Single CAS winner. Either sold, or expired with a refund. Never both. |
| Double click on reserve | The second request gets 409 `SEATS_UNAVAILABLE` (the seats are already held by the first). |

## 12. Configuration (env)

| Var | Default | Used by |
|---|---|---|
| `HZ_CLUSTER_NAME` | `cinema` | all |
| `HZ_MEMBERS` | `hz1:5701,hz2:5701,hz3:5701` | all |
| `NEAR_CACHE_ENABLED` | `true` | ticket-service |
| `NEAR_CACHE_MAX_SIZE` | `100000` | ticket-service |
| `NEAR_CACHE_TTL_SECONDS` | `10` | ticket-service |
| `HOLD_SECONDS` | `300` | ticket-service |
| `PAYMENT_EXTENSION_SECONDS` | `180` | payment-service |
| `MAX_SEATS_PER_RESERVATION` | `6` | ticket-service |
| `REAPER_INTERVAL_MS` | `1000` | ticket-service |
| `SETTLE_GRACE_MS` | `5000` | ticket-service |
| `RESERVATION_RETENTION_SECONDS` | `3600` | ticket-service |
| `MAX_PENDING_PERSISTENCE_TASKS` | `10000` | ticket, payment |
| `MAX_PENDING_SSE_TASKS` | `10000` | ticket, payment |
| `LOADER_INTERVAL_MS` | `1000` | worker |
| `PERSIST_BATCH_MAX` | `500` | worker |
| `REDIS_URL` | `redis://redis:6379/0` | ticket, payment |
| `DATABASE_URL` | — | worker |
| `EVENT_CHANNEL` | `events` | ticket, payment (must match sse-gateway) |
| `JWT_AUDIENCE` | `cinema` | sse-gateway |
| `PUBLIC_KEY_PATH` | `/keys/public_key.pem` | sse-gateway |

## 13. Out of scope / known gaps (documented, not built)

- Rebuilding Hazelcast state from Postgres after a full cluster loss.
- Per-user limit on concurrent reservations (a bot can hold many seats through many requests).
- Auth (see `docs/auth.md`).
- Closing a sale or deleting a showtime.
- Multi-host clock synchronization.

## 14. Testing and acceptance criteria

### Unit (per service, no infrastructure)

- Fake `Clock`, fake `IdGenerator`, and in-memory fake repositories that implement real CAS semantics (they compare the expected value and fail on mismatch).
- Every state-machine transition, guard and error code.
- Payment start called repeatedly gives one extension.
- Late payment complete gives refund.
- Reserve rollback on the 3rd of 4 seats leaves seats 1–2 available and no reservation entry.
- Loader re-run after a crash at each step.
- Consumer version ordering.

### Integration (real 3-member cluster, Redis and Postgres via `docker-compose.test.yml`)

- Repository adapters against a real Hazelcast: CAS, predicates, ringbuffer, near cache invalidation.
- **Near-cache staleness:** reserve through replica A, then the seat map through replica B shows `held` within 1 s.

### E2E (through nginx, test env `HOLD_SECONDS=3`, `PAYMENT_EXTENSION_SECONDS=3`)

1. **Single-seat contention:** 500 concurrent reserve requests from 500 users for the same seat. Exactly one 202 and 499 409s.
2. **Overlapping multi-seat:** in a 10×10 hall, 300 concurrent requests of 1–6 random seats each. Afterwards, no seat is referenced by two reservations in `held/paying/sold`. Every seat value in Hazelcast matches the reservation states. Postgres matches after the consumer drains.
3. **Expiry:** after a hold expires, the seat is available, the SSE `seats.released(expired)` is received, and the reservation is `expired` both in the API and in Postgres.
4. **Start idempotency:** 10 concurrent start calls produce one identical `expires_at` that equals original + extension.
5. **Late payment:** start, wait past the deadline, complete gives 409 `PAYMENT_TOO_LATE` with a refund. The seats are released and the `payments` row is `refunded`.
6. **Deadline race:** for 200 reservations, fire complete at roughly the deadline while the reaper runs. Each ends as either sold, or expired with a refund. `invariant_violations` is empty.
7. **Sold is final:** reserving a sold seat gives 409.
8. **Sale timing:** reserving before `sale_opens_at` gives 409 `SALE_NOT_OPEN`. It opens automatically once the time passes.
9. **SSE:** every event type is received with the correct audience. A second user does not receive the first user's `reservation.*` events.
10. **Worker restart:** stop the worker, do sales, start the worker. Postgres catches up from the stored offset.
11. **Member loss:** `scripts/chaos-kill-member.sh` kills one Hazelcast member during test 2. All invariants still hold.
12. **Redis outage:** with Redis killed, reserve, start and complete keep working with no errors, SSE events are dropped, and SSE recovers after Redis returns.
13. **Payments by ref:** complete without start sells; a second ref after a refund gets its own refund row and its own `reservation.payment_failed`; a new ref on a sold reservation is `ALREADY_PAID` and refunded.

## 15. Benchmark (`loadtest/`, k6 in Docker)

Scenarios, each run with `NEAR_CACHE_ENABLED=true` (seat map from per-key near-cached `get`) and again with `false` (seat map from one `get_all` to the members):

- seat map read throughput and latency
- reserve under contention (hot hall) and without contention (many halls)

Report p50, p95, p99, req/s and error rate in `docs/benchmark.md`, with machine specs. The conclusion must be stated in numbers. Do not claim anything the numbers don't show.
