# HTTP API

Base URL: `http://localhost:8080` (nginx). All bodies are JSON with `snake_case` fields. API timestamps are ISO-8601 UTC with milliseconds (`2030-12-01T14:30:00.000Z`). Money is an integer in the smallest currency unit.

Every error has the same shape:

```json
{"code": "STABLE_CODE", "message": "human readable", "details": {}}
```

Every response from a Python service carries `X-Service` and `X-Instance` headers (decision D-006).

Every example below is a real response captured through nginx from the running stack (`docker compose up`). Only the `Date`, `Server`, `Connection` and `X-Instance` headers were removed.

### Errors common to every ticket and payment route

**503 SPACE_UNAVAILABLE**: a Hazelcast operation failed, for example because the connection to a member dropped while the member was dying (decision D-030). It is safe to retry: the request either did not change anything, or its rollback released what it acquired (D-029, D-032). Captured during `docker kill --signal KILL cinema-hz2-1` under a burst of 900 single-seat reserves (27 of the 900 got 503):

```
HTTP/1.1 503 Service Unavailable
Content-Type: application/json
Content-Length: 97
x-service: ticket-service

{"code":"SPACE_UNAVAILABLE","message":"the space is temporarily unavailable; retry","details":{}}
```

In the same Phase 5 burst, 39 requests for distinct free seats got a false `409 SEATS_UNAVAILABLE` with `reason: "taken"`, because a member applied a seat CAS twice during the failover (R-29). Since Phase 6, a `False` acquire is re-checked with a member-side ownership CAS, and the reserve continues when the seat is in fact held by this reservation (design §5.3). The burst was not re-run after the change.

---

## Admin (worker): `/api/admin`

There is no authentication today (see `docs/auth.md`).

### POST `/api/admin/showtimes`

Creates a showtime in Postgres with status `scheduled`. The loader opens the sale in Hazelcast once `sale_opens_at` passes.

Validation:
- `title` and `hall`: non-empty strings, at most 200 characters
- `rows` and `cols`: integers from 1 to 50 (JSON integers only, so `"10"` is rejected)
- `price`: integer > 0
- `sale_opens_at`: timezone-aware ISO-8601 timestamp
- unknown fields are rejected

```
curl -s -X POST localhost:8080/api/admin/showtimes -H 'content-type: application/json' \
  -d '{"title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-01T18:00:00+03:30"}'
```

**201 Created**
```json
{"id":"01a21c62-c460-709b-a853-d82607de6afa","title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-01T14:30:00.000Z","status":"scheduled","created_at":"2026-11-27T09:42:44.576Z","updated_at":"2026-11-27T09:42:44.576Z"}
```

**400 INVALID_SHOWTIME**, value out of range:
```json
{"code":"INVALID_SHOWTIME","message":"rows must be an integer from 1 to 50","details":{"field":"rows"}}
```

**400 INVALID_SHOWTIME**, timestamp without a timezone:
```json
{"code":"INVALID_SHOWTIME","message":"sale_opens_at must be a timezone-aware timestamp","details":{"field":"sale_opens_at"}}
```

**400 INVALID_SHOWTIME**, wrong type, missing field or malformed JSON:
```json
{"code":"INVALID_SHOWTIME","message":"showtime is invalid","details":{"errors":[{"location":["body","rows"],"message":"Input should be a valid integer"}]}}
```

### GET `/api/admin/showtimes/{id}`

Returns the Postgres row plus `hazelcast_status`: the status of the entry in the space (`"loading"`, `"open"`), or `null` if the sale has not been loaded.

```
curl -s localhost:8080/api/admin/showtimes/01a21c62-c460-709b-a853-d82607de6afa
```

**200 OK**, not yet on sale:
```json
{"id":"01a21c62-c460-709b-a853-d82607de6afa","title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-01T14:30:00.000Z","status":"scheduled","created_at":"2026-11-27T09:42:44.576Z","updated_at":"2026-11-27T09:42:44.576Z","hazelcast_status":null}
```

**200 OK**, after the sale opened:
```json
{"id":"01a21c62-c4d2-763b-8d06-afee4f7a84a2","title":"Arrival","hall":"Hall 2","rows":5,"cols":8,"price":900000,"sale_opens_at":"2026-11-27T09:42:45.000Z","status":"open","created_at":"2026-11-27T09:42:44.690Z","updated_at":"2026-11-27T09:42:45.952Z","hazelcast_status":"open"}
```

**404 SHOWTIME_NOT_FOUND** (also for ids that are not UUIDs):
```json
{"code":"SHOWTIME_NOT_FOUND","message":"showtime not found","details":{"showtime_id":"0193a1c2-0000-7000-8000-000000000000"}}
```

### PATCH `/api/admin/showtimes/{id}`

Moves `sale_opens_at`. This is allowed only while the status is `scheduled`.

```
curl -s -X PATCH localhost:8080/api/admin/showtimes/01a21c62-c460-709b-a853-d82607de6afa \
  -H 'content-type: application/json' -d '{"sale_opens_at":"2030-12-02T18:00:00Z"}'
```

**200 OK**
```json
{"id":"01a21c62-c460-709b-a853-d82607de6afa","title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-02T18:00:00.000Z","status":"scheduled","created_at":"2026-11-27T09:42:44.576Z","updated_at":"2026-11-27T09:42:44.651Z"}
```

**409 SHOWTIME_ALREADY_LOADING**
```json
{"code":"SHOWTIME_ALREADY_LOADING","message":"showtime sale is already loading or open","details":{"showtime_id":"01a21c62-c4d2-763b-8d06-afee4f7a84a2","status":"open"}}
```

**404 SHOWTIME_NOT_FOUND** has the same shape as for GET. **400 INVALID_SHOWTIME** is returned for a naive or malformed `sale_opens_at`.

---

## Tickets (ticket-service): `/api/tickets`

User routes need `X-User-Id` (see `docs/auth.md`). A missing, empty or longer-than-200-character value gives:

**401 USER_REQUIRED**
```json
{"code":"USER_REQUIRED","message":"X-User-Id header is required","details":{}}
```

No Postgres access and no awaited Redis or ringbuffer call happens on any of these routes (design §2).

### GET `/api/tickets/showtimes/{id}/seats`

The seat map. It is a *view* built from the near cache (design §5.2) and may be a few milliseconds stale. Seat states are `available`, `held`, `sold`, and `unavailable` (the seat key is missing, so the seat fails closed). It needs no user.

```
curl -s localhost:8080/api/tickets/showtimes/01a21c6f-6ef6-72ea-aea4-a7b32fa3a8e3/seats
```

**200 OK** (after a reservation of seats 1-1 and 1-2)
```json
{"showtime_id":"01a21c6f-6ef6-72ea-aea4-a7b32fa3a8e3","title":"Arrival","hall":"Hall 2","rows":2,"cols":3,"price":900000,"seats":[{"row":1,"col":1,"state":"held"},{"row":1,"col":2,"state":"held"},{"row":1,"col":3,"state":"available"},{"row":2,"col":1,"state":"available"},{"row":2,"col":2,"state":"available"},{"row":2,"col":3,"state":"available"}]}
```

**404 SHOWTIME_NOT_FOUND**. This is also returned **before** the sale opens, because the space has no entry until the loader runs (decision D-017):
```json
{"code":"SHOWTIME_NOT_FOUND","message":"showtime not found","details":{"showtime_id":"0193a1c2-0000-7000-8000-000000000000"}}
```

**409 SALE_NOT_OPEN** (the entry exists but is still `loading`):
```json
{"code":"SALE_NOT_OPEN","message":"sale is not open yet","details":{"showtime_id":"01a21c6f-b016-7206-859f-f4cc258ecd9f"}}
```

### POST `/api/tickets/showtimes/{id}/reservations`

Body `{"seats": [{"row": r, "col": c}, ...]}` with 1 to `MAX_SEATS_PER_RESERVATION` (6) distinct seats inside the hall. Seats are acquired in sorted order, and the response lists them sorted.

```
curl -s -X POST localhost:8080/api/tickets/showtimes/01a21c6f-6ef6-72ea-aea4-a7b32fa3a8e3/reservations \
  -H 'content-type: application/json' -H 'X-User-Id: alice' \
  -d '{"seats":[{"row":1,"col":2},{"row":1,"col":1}]}'
```

**202 Accepted.** The seats are locked to you in the space. Wait for SSE `reservation.confirmed` (the hold is durably on its way to Postgres) or poll GET below.
```json
{"reservation_id":"01a21c6f-791a-75a1-9afd-06f665c767cc","status":"pending","seats":[{"row":1,"col":1},{"row":1,"col":2}],"amount":1800000,"expires_at":"2026-11-27T10:01:37.274Z"}
```

**409 SEATS_UNAVAILABLE.** `details.seat` is the first seat, in sorted order, that could not be taken. `details.reason` is `taken`, or `hold_expired_during_reserve` (decision D-015).
```json
{"code":"SEATS_UNAVAILABLE","message":"seat is not available","details":{"seat":{"row":1,"col":1},"reason":"taken"}}
```

**400 INVALID_SEATS** has four forms:
```json
{"code":"INVALID_SEATS","message":"between 1 and 6 seats are required","details":{"count":0,"max":6}}
```
```json
{"code":"INVALID_SEATS","message":"duplicate seat","details":{"seat":{"row":2,"col":1}}}
```
```json
{"code":"INVALID_SEATS","message":"seat is outside the hall","details":{"seat":{"row":3,"col":1},"rows":2,"cols":3}}
```
```json
{"code":"INVALID_SEATS","message":"seats are invalid","details":{"errors":[{"location":["body","seats","0","row"],"message":"Input should be a valid integer"}]}}
```

**404 SHOWTIME_NOT_FOUND** and **409 SALE_NOT_OPEN** have the same bodies as for the seat map. **401 USER_REQUIRED** is shown above.

### GET `/api/tickets/reservations/{id}`

Read directly from the members (no near cache). Only the owner can read it; anyone else gets 404, so existence does not leak. If the hold is past its deadline, this call performs the expiry itself (decision D-016).

```
curl -s localhost:8080/api/tickets/reservations/01a220ac-689a-7184-b0c4-5906ab57fc47 -H 'X-User-Id: alice'
```

**200 OK**, held:
```json
{"reservation_id":"01a220ac-689a-7184-b0c4-5906ab57fc47","showtime_id":"01a220ac-67af-7196-865c-a03e23064e08","seats":[{"row":1,"col":1},{"row":1,"col":2}],"amount":1800000,"status":"held","expires_at":"2026-11-28T05:41:59.610Z","payments":[]}
```

**200 OK**, sold, after a second payment with another ref was refunded (design §5.8 step 6):
```json
{"reservation_id":"01a220ac-689a-7184-b0c4-5906ab57fc47","showtime_id":"01a220ac-67af-7196-865c-a03e23064e08","seats":[{"row":1,"col":1},{"row":1,"col":2}],"amount":1800000,"status":"sold","expires_at":"2026-11-28T05:41:59.610Z","payments":[{"ref":"gw-7f3a-054139","result":"paid","reason":null,"recorded_at":"2026-11-28T05:41:39.632Z"},{"ref":"gw-9b21-054139","result":"refunded","reason":"reservation was already paid with another payment","recorded_at":"2026-11-28T05:41:39.651Z"}]}
```

**200 OK**, expired after a payment arrived too late, then a second ref arrived:
```json
{"reservation_id":"01a220ac-68dc-7028-996d-488b9ced0fcc","showtime_id":"01a220ac-67af-7196-865c-a03e23064e08","seats":[{"row":2,"col":1}],"amount":900000,"status":"expired","expires_at":"2026-11-28T05:42:09.676Z","payments":[{"ref":"gw-late-054139","result":"refunded","reason":"hold expired before payment completed","recorded_at":"2026-11-28T05:42:09.714Z"},{"ref":"gw-late-2-054139","result":"refunded","reason":"reservation was not active when payment arrived","recorded_at":"2026-11-28T05:42:09.726Z"}]}
```

`status` is one of `held`, `paying`, `sold`, `expired`, `cancelled`. `payments` lists every `payment_ref` received, in arrival order: `{"ref", "result": "paid"|"refunded", "reason", "recorded_at"}`. At most one entry is `paid` (decisions D-036 to D-038).

**404 RESERVATION_NOT_FOUND** (missing, or not yours):
```json
{"code":"RESERVATION_NOT_FOUND","message":"reservation not found","details":{"reservation_id":"01a21c6f-791a-75a1-9afd-06f665c767cc"}}
```

### DELETE `/api/tickets/reservations/{id}`

Cancels a `held` reservation. This is owner only. It is not allowed once payment has started.

```
curl -s -X DELETE localhost:8080/api/tickets/reservations/01a21c6f-791a-75a1-9afd-06f665c767cc -H 'X-User-Id: alice'
```

**200 OK**
```json
{"reservation_id":"01a21c6f-791a-75a1-9afd-06f665c767cc","status":"cancelled"}
```

**409 RESERVATION_NOT_CANCELLABLE** (`details.status` is the current status: `paying`, `sold`, `expired` or `cancelled`):
```json
{"code":"RESERVATION_NOT_CANCELLABLE","message":"only a held reservation can be cancelled","details":{"reservation_id":"01a21c6f-791a-75a1-9afd-06f665c767cc","status":"cancelled"}}
```
```json
{"code":"RESERVATION_NOT_CANCELLABLE","message":"only a held reservation can be cancelled","details":{"reservation_id":"01a21c6f-b15a-769d-ad4c-9ca35fef210a","status":"expired"}}
```

**404 RESERVATION_NOT_FOUND** and **401 USER_REQUIRED** are as above.

---

## Payments (payment-service): `/api/payments`

The gateway is simulated: `POST /complete` means "the gateway reports the money was taken". User routes need `X-User-Id`, and **401 USER_REQUIRED** is the same as for tickets. The examples in this section were captured through nginx on the test stack (`HOLD_SECONDS=3`, `PAYMENT_EXTENSION_SECONDS=3`), because the time-dependent cases need short windows.

### POST `/api/payments/reservations/{id}/start`

Moves `held` to `paying` and extends `expires_at` by `PAYMENT_EXTENSION_SECONDS`, **once** (design §4.1). Repeated or concurrent calls return the same deadline (e2e test 4: 10 concurrent calls, one deadline).

```
curl -s -X POST localhost:8080/api/payments/reservations/01a21c78-b2b9-7749-9488-99b1411d91b7/start -H 'X-User-Id: alice'
```

**200 OK**, first call and every repeat:
```json
{"reservation_id":"01a21c78-b2b9-7749-9488-99b1411d91b7","status":"paying","amount":1800000,"expires_at":"2026-11-27T10:06:47.849Z"}
```

**409 RESERVATION_EXPIRED.** The hold's deadline passed before start, and this call expired it:
```json
{"code":"RESERVATION_EXPIRED","message":"the hold expired before payment started","details":{"reservation_id":"01a21c79-0209-70c6-9199-283fd07b91db"}}
```

**409 RESERVATION_NOT_ACTIVE.** The reservation is already `expired` (for example, by a reaper) or `cancelled`:
```json
{"code":"RESERVATION_NOT_ACTIVE","message":"reservation is no longer active","details":{"reservation_id":"01a21c78-b2dd-7395-a0df-ac3148e382e4","status":"cancelled"}}
```
```json
{"code":"RESERVATION_NOT_ACTIVE","message":"reservation is no longer active","details":{"reservation_id":"01a21c78-b2ed-76e0-9a5f-5c9d122f86ea","status":"expired"}}
```

**409 ALREADY_PAID**
```json
{"code":"ALREADY_PAID","message":"reservation is already paid","details":{"reservation_id":"01a220ac-689a-7184-b0c4-5906ab57fc47"}}
```

**404 RESERVATION_NOT_FOUND** (missing, or not yours):
```json
{"code":"RESERVATION_NOT_FOUND","message":"reservation not found","details":{"reservation_id":"01a21c78-b2b9-7749-9488-99b1411d91b7"}}
```

### POST `/api/payments/reservations/{id}/complete`

Body `{"payment_ref": "<gateway reference>"}`: a non-empty string of at most 200 characters. `/start` is **not** required: `complete` on a `held` reservation sells it directly (design §5.8). Every `payment_ref` is recorded exactly once, and a repeated ref replays its stored answer. The examples were captured on the full stack started with `HOLD_SECONDS=20 PAYMENT_EXTENSION_SECONDS=10`.

```
curl -s -X POST localhost:8080/api/payments/reservations/01a220ac-689a-7184-b0c4-5906ab57fc47/complete \
  -H 'content-type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-7f3a-054139"}'
```

**200 OK**, on a `held` reservation without `/start`. Repeating the call with the same `payment_ref` returns the same body:
```json
{"reservation_id":"01a220ac-689a-7184-b0c4-5906ab57fc47","status":"paid","payment_ref":"gw-7f3a-054139"}
```

**409 ALREADY_PAID** with a refund block. The reservation is sold, and this is a **new** ref: it is recorded as refunded (D-036), and `reservation.payment_failed` is sent:
```json
{"code":"ALREADY_PAID","message":"reservation is already paid","details":{"reservation_id":"01a220ac-689a-7184-b0c4-5906ab57fc47","payment_ref":"gw-9b21-054139","refund":{"amount":1800000,"reason":"reservation was already paid with another payment"}}}
```

**409 PAYMENT_TOO_LATE.** The money must be refunded, and `details.refund` says how much and why. Repeating the call with the same ref returns the stored body.

The hold (here `paying`; a due `held` gives the same answer) expired before the payment arrived, and this call expired it:
```json
{"code":"PAYMENT_TOO_LATE","message":"payment arrived after the reservation ended; it will be refunded","details":{"reservation_id":"01a220ac-68dc-7028-996d-488b9ced0fcc","payment_ref":"gw-late-054139","refund":{"amount":900000,"reason":"hold expired before payment completed"}}}
```
```json
{"code":"PAYMENT_TOO_LATE","message":"payment arrived after the reservation ended; it will be refunded","details":{"reservation_id":"01a220ac-de51-729d-8524-cb8f5d37518b","payment_ref":"gw-held-late-054139","refund":{"amount":900000,"reason":"hold expired before payment completed"}}}
```

The reservation had already ended (expired by a reaper or by an earlier payment, or cancelled), and this is a new ref. It gets its own refund record and its own event:
```json
{"code":"PAYMENT_TOO_LATE","message":"payment arrived after the reservation ended; it will be refunded","details":{"reservation_id":"01a220ac-68dc-7028-996d-488b9ced0fcc","payment_ref":"gw-late-2-054139","refund":{"amount":900000,"reason":"reservation was not active when payment arrived"}}}
```

**400 INVALID_PAYMENT_REQUEST** (decision D-011):
```json
{"code":"INVALID_PAYMENT_REQUEST","message":"payment request is invalid","details":{"errors":[{"location":["body","payment_ref"],"message":"Field required"},{"location":["body","ref"],"message":"Extra inputs are not permitted"}]}}
```

**404 RESERVATION_NOT_FOUND** and **401 USER_REQUIRED** are as above.
