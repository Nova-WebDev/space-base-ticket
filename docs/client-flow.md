# Client flow: a full purchase with curl and an SSE listener

There is no frontend. This walkthrough is the reference for client developers. **Every request, response and SSE frame below was captured from the running stack** by `scripts/capture-client-flow.sh` on 2026-11-28T06:41:24Z. Nothing was written by hand except the prose. Ids and timestamps are real.

The stack ran with `HOLD_SECONDS=20` and `PAYMENT_EXTENSION_SECONDS=10` so the expiry paths finish in seconds:

```sh
./scripts/gen-dev-keys.sh
HOLD_SECONDS=20 PAYMENT_EXTENSION_SECONDS=10 docker compose up -d --build --wait
export BASE=http://localhost:8080
export ALICE_TOKEN=$(./scripts/mint-dev-token.sh alice)
export BOB_TOKEN=$(./scripts/mint-dev-token.sh bob)
./scripts/capture-client-flow.sh
```

## Rules every client must follow

1. **Identity.** Send `X-User-Id` on every user route. The SSE connection authenticates with the cookie `access_token`, an EdDSA JWT whose `sub` equals that same user id (see `docs/auth.md`). User-targeted events are routed by `sub`.
2. **Open the SSE connection first**, then fetch the seat map, then apply `seats.*` events to it. Broadcast events are global: filter by `data.showtime_id` (the gateway has no topics, R-08).
3. **SSE delivery is at most once.** Redis pub/sub drops anything published while you are disconnected, and the gateway does not replay. **After every (re)connect, re-fetch the seat map and your reservation.** Section 8 shows a missed event.
4. **Use `meta.version`** to drop stale events: ignore a `reservation.*` event whose version is lower than the reservation version you already have. Each transition is published by exactly one actor (design §4), so a repeated `(event, meta.version)` pair is not expected; ignoring one is still safe.
5. **The seat map is a view.** It can be a few milliseconds stale. Only `POST /reservations` decides; a 409 `SEATS_UNAVAILABLE` is the authoritative answer.
6. **202 pending** means the seats are locked to you. `reservation.confirmed` means the hold is also on its way to Postgres. You may pay as soon as you have the 202. Waiting for `reservation.confirmed`, or polling `GET /reservations/{id}`, is recommended. `POST /start` is optional: it only extends the deadline once (section 6 shows a payment without it).
7. **Every `payment_ref` is recorded exactly once.** A repeated ref replays its stored answer. A new ref for a reservation that has ended, or that is already paid, is recorded as a refund and gets its own `reservation.payment_failed`.
8. Timestamps are ISO-8601 UTC. Money is an integer in the smallest currency unit.

## 1. Happy path: reserve, pay, sold

An admin creates a showtime whose sale is already open. The loader opens it within about a second.

```sh
curl -X POST $BASE/api/admin/showtimes -H 'Content-Type: application/json' -d '{"title":"Happy path","hall":"Hall 1","rows":4,"cols":6,"price":150000,"sale_opens_at":"2026-11-28T06:41:23Z"}' 
```
```
HTTP 201
{
  "id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "title": "Happy path",
  "hall": "Hall 1",
  "rows": 4,
  "cols": 6,
  "price": 150000,
  "sale_opens_at": "2026-11-28T06:41:23.000Z",
  "status": "scheduled",
  "created_at": "2026-11-28T06:41:24.418Z",
  "updated_at": "2026-11-28T06:41:24.418Z"
}
```

Alice and Bob each open an SSE connection (shown at the end of the section). Alice loads the seat map:

```sh
curl $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/seats 
```
```
HTTP 200
{
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "title": "Happy path",
  "hall": "Hall 1",
  "rows": 4,
  "cols": 6,
  "price": 150000,
  "seats": [
    {
      "row": 1,
      "col": 1,
      "state": "available"
    },
    {
      "row": 1,
      "col": 2,
      "state": "available"
    },
    {
      "row": 1,
      "col": 3,
      "state": "available"
    },
    {
      "row": 1,
      "col": 4,
      "state": "available"
    },
    {
      "row": 1,
      "col": 5,
      "state": "available"
    },
    {
      "row": 1,
      "col": 6,
      "state": "available"
    },
    {
      "row": 2,
      "col": 1,
      "state": "available"
    },
    {
      "row": 2,
      "col": 2,
      "state": "available"
    },
    {
      "row": 2,
      "col": 3,
      "state": "available"
    },
    {
      "row": 2,
      "col": 4,
      "state": "available"
    },
    {
      "row": 2,
      "col": 5,
      "state": "available"
    },
    {
      "row": 2,
      "col": 6,
      "state": "available"
    },
    {
      "row": 3,
      "col": 1,
      "state": "available"
    },
    {
      "row": 3,
      "col": 2,
      "state": "available"
    },
    {
      "row": 3,
      "col": 3,
      "state": "available"
    },
    {
      "row": 3,
      "col": 4,
      "state": "available"
    },
    {
      "row": 3,
      "col": 5,
      "state": "available"
    },
    {
      "row": 3,
      "col": 6,
      "state": "available"
    },
    {
      "row": 4,
      "col": 1,
      "state": "available"
    },
    {
      "row": 4,
      "col": 2,
      "state": "available"
    },
    {
      "row": 4,
      "col": 3,
      "state": "available"
    },
    {
      "row": 4,
      "col": 4,
      "state": "available"
    },
    {
      "row": 4,
      "col": 5,
      "state": "available"
    },
    {
      "row": 4,
      "col": 6,
      "state": "available"
    }
  ]
}
```

Alice reserves two seats. The response is **202 pending**: the seats are hers in the space.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":2,"col":3},{"row":2,"col":4}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "status": "pending",
  "seats": [
    {
      "row": 2,
      "col": 3
    },
    {
      "row": 2,
      "col": 4
    }
  ],
  "amount": 300000,
  "expires_at": "2026-11-28T06:41:46.741Z"
}
```

Alice polls her reservation (the alternative to waiting for `reservation.confirmed`):

```sh
curl $BASE/api/tickets/reservations/01a220e3-24d5-7401-8091-909ede81b6c3 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "seats": [
    {
      "row": 2,
      "col": 3
    },
    {
      "row": 2,
      "col": 4
    }
  ],
  "amount": 300000,
  "status": "held",
  "expires_at": "2026-11-28T06:41:46.741Z",
  "payments": []
}
```

Alice starts the payment. The deadline is extended once, by `PAYMENT_EXTENSION_SECONDS`. Repeating the call returns the same deadline.

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-24d5-7401-8091-909ede81b6c3/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "status": "paying",
  "amount": 300000,
  "expires_at": "2026-11-28T06:41:56.741Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-24d5-7401-8091-909ede81b6c3/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "status": "paying",
  "amount": 300000,
  "expires_at": "2026-11-28T06:41:56.741Z"
}
```

The gateway reports the money as taken, and the client completes the payment. Repeating it with the same `payment_ref` is idempotent.

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-24d5-7401-8091-909ede81b6c3/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1-064124"}' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "status": "paid",
  "payment_ref": "gw-happy-1-064124"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-24d5-7401-8091-909ede81b6c3/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1-064124"}' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "status": "paid",
  "payment_ref": "gw-happy-1-064124"
}
```

```sh
curl $BASE/api/tickets/reservations/01a220e3-24d5-7401-8091-909ede81b6c3 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-24d5-7401-8091-909ede81b6c3",
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "seats": [
    {
      "row": 2,
      "col": 3
    },
    {
      "row": 2,
      "col": 4
    }
  ],
  "amount": 300000,
  "status": "sold",
  "expires_at": "2026-11-28T06:41:56.741Z",
  "payments": [
    {
      "ref": "gw-happy-1-064124",
      "result": "paid",
      "reason": null,
      "recorded_at": "2026-11-28T06:41:27.338Z"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-24e9-769f-9eb9-c611d4778d93","type":"seats.held","occurred_at":"2026-11-28T06:41:26.761Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-24f4-721c-ae44-b4cbcef0edbf","type":"reservation.confirmed","occurred_at":"2026-11-28T06:41:26.772Z","version":1},"data":{"reservation_id":"01a220e3-24d5-7401-8091-909ede81b6c3","showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":2,"col":3},{"row":2,"col":4}],"amount":300000,"expires_at":"2026-11-28T06:41:46.741Z"}}

event: reservation.payment_started
data: {"event":"reservation.payment_started","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-270c-70d3-ab5b-e75c07b927b1","type":"reservation.payment_started","occurred_at":"2026-11-28T06:41:27.308Z","version":2},"data":{"reservation_id":"01a220e3-24d5-7401-8091-909ede81b6c3","expires_at":"2026-11-28T06:41:56.741Z"}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-2732-73e3-8146-bb5acd977956","type":"seats.sold","occurred_at":"2026-11-28T06:41:27.346Z","version":3},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: reservation.paid
data: {"event":"reservation.paid","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-2732-73e3-8146-bb5ba842d9c1","type":"reservation.paid","occurred_at":"2026-11-28T06:41:27.346Z","version":3},"data":{"reservation_id":"01a220e3-24d5-7401-8091-909ede81b6c3","payment_ref":"gw-happy-1-064124"}}

```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-24e9-769f-9eb9-c611d4778d93","type":"seats.held","occurred_at":"2026-11-28T06:41:26.761Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-2732-73e3-8146-bb5acd977956","type":"seats.sold","occurred_at":"2026-11-28T06:41:27.346Z","version":3},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

```

Bob receives only the broadcast `seats.*` events. The `reservation.*` events reach Alice alone.

## 2. Seat conflict

Bob tries to buy a seat Alice already bought, then two seats where one is free and one is sold. The whole request fails, `details.seat` names the first seat that failed, and nothing is held.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":3}]}' 
```
```
HTTP 409
{
  "code": "SEATS_UNAVAILABLE",
  "message": "seat is not available",
  "details": {
    "seat": {
      "row": 2,
      "col": 3
    },
    "reason": "taken"
  }
}
```

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":5},{"row":2,"col":4}]}' 
```
```
HTTP 409
{
  "code": "SEATS_UNAVAILABLE",
  "message": "seat is not available",
  "details": {
    "seat": {
      "row": 2,
      "col": 4
    },
    "reason": "taken"
  }
}
```

A double click: Bob sends the same request twice. The second request loses, because the seats are already held by the first.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220e3-3154-712b-bbc9-08e64d9f0c8e",
  "status": "pending",
  "seats": [
    {
      "row": 4,
      "col": 1
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T06:41:49.940Z"
}
```

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}' 
```
```
HTTP 409
{
  "code": "SEATS_UNAVAILABLE",
  "message": "seat is not available",
  "details": {
    "seat": {
      "row": 4,
      "col": 1
    },
    "reason": "taken"
  }
}
```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-3157-7368-894c-eac9225682cb","type":"seats.held","occurred_at":"2026-11-28T06:41:29.943Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":4,"col":1}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-315b-758c-b023-55513712b6aa","type":"reservation.confirmed","occurred_at":"2026-11-28T06:41:29.947Z","version":1},"data":{"reservation_id":"01a220e3-3154-712b-bbc9-08e64d9f0c8e","showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":4,"col":1}],"amount":150000,"expires_at":"2026-11-28T06:41:49.940Z"}}

```

Only the successful reservation produced events. Failed reservations publish nothing.

## 3. Cancel

Bob cancels the hold from the double click. Cancel is allowed only while the reservation is `held`, and only by its owner. Another user gets 404.

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a220e3-3154-712b-bbc9-08e64d9f0c8e -H 'X-User-Id: alice' 
```
```
HTTP 404
{
  "code": "RESERVATION_NOT_FOUND",
  "message": "reservation not found",
  "details": {
    "reservation_id": "01a220e3-3154-712b-bbc9-08e64d9f0c8e"
  }
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a220e3-3154-712b-bbc9-08e64d9f0c8e -H 'X-User-Id: bob' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-3154-712b-bbc9-08e64d9f0c8e",
  "status": "cancelled"
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a220e3-3154-712b-bbc9-08e64d9f0c8e -H 'X-User-Id: bob' 
```
```
HTTP 409
{
  "code": "RESERVATION_NOT_CANCELLABLE",
  "message": "only a held reservation can be cancelled",
  "details": {
    "reservation_id": "01a220e3-3154-712b-bbc9-08e64d9f0c8e",
    "status": "cancelled"
  }
}
```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-3b5d-70d1-894f-6f4634d219bf","type":"seats.released","occurred_at":"2026-11-28T06:41:32.509Z","version":2},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":4,"col":1}],"reason":"cancelled"}}

```

## 4. Hold expiry

Alice reserves and does nothing. After `HOLD_SECONDS` (20 s) a reaper expires the hold and releases the seats.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":1},{"row":3,"col":2}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220e3-492f-74a8-91f5-b410292dc699",
  "status": "pending",
  "seats": [
    {
      "row": 3,
      "col": 1
    },
    {
      "row": 3,
      "col": 2
    }
  ],
  "amount": 300000,
  "expires_at": "2026-11-28T06:41:56.047Z"
}
```

About 23 s later:

```sh
curl $BASE/api/tickets/reservations/01a220e3-492f-74a8-91f5-b410292dc699 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-492f-74a8-91f5-b410292dc699",
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "seats": [
    {
      "row": 3,
      "col": 1
    },
    {
      "row": 3,
      "col": 2
    }
  ],
  "amount": 300000,
  "status": "expired",
  "expires_at": "2026-11-28T06:41:56.047Z",
  "payments": []
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-492f-74a8-91f5-b410292dc699/start -H 'X-User-Id: alice' 
```
```
HTTP 409
{
  "code": "RESERVATION_NOT_ACTIVE",
  "message": "reservation is no longer active",
  "details": {
    "reservation_id": "01a220e3-492f-74a8-91f5-b410292dc699",
    "status": "expired"
  }
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-493a-7760-a383-13cb7af77414","type":"seats.held","occurred_at":"2026-11-28T06:41:36.058Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":1},{"row":3,"col":2}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-493f-7417-aa14-d465938a139e","type":"reservation.confirmed","occurred_at":"2026-11-28T06:41:36.063Z","version":1},"data":{"reservation_id":"01a220e3-492f-74a8-91f5-b410292dc699","showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":1},{"row":3,"col":2}],"amount":300000,"expires_at":"2026-11-28T06:41:56.047Z"}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-975b-761c-be2c-a0fe10e3410f","type":"seats.released","occurred_at":"2026-11-28T06:41:56.059Z","version":2},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":1},{"row":3,"col":2}],"reason":"expired"}}

event: reservation.expired
data: {"event":"reservation.expired","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-975b-761c-be2c-a0ff37f50f2e","type":"reservation.expired","occurred_at":"2026-11-28T06:41:56.059Z","version":2},"data":{"reservation_id":"01a220e3-492f-74a8-91f5-b410292dc699"}}

```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-493a-7760-a383-13cb7af77414","type":"seats.held","occurred_at":"2026-11-28T06:41:36.058Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":1},{"row":3,"col":2}]}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-975b-761c-be2c-a0fe10e3410f","type":"seats.released","occurred_at":"2026-11-28T06:41:56.059Z","version":2},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":1},{"row":3,"col":2}],"reason":"expired"}}

```

## 5. Late payment with refund

Alice reserves and starts the payment, but the gateway answers after the extended deadline (hold + 10 s). The money is recorded for refund, the seats are released, and the response is 409 `PAYMENT_TOO_LATE` with a refund block.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":5}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
  "status": "pending",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T06:42:21.624Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-ad18-7747-bdd5-a7e73fea5da5/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
  "status": "paying",
  "amount": 150000,
  "expires_at": "2026-11-28T06:42:31.624Z"
}
```

About 32 s later, after the deadline:

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-ad18-7747-bdd5-a7e73fea5da5/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1-064124"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
    "payment_ref": "gw-late-1-064124",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-ad18-7747-bdd5-a7e73fea5da5/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1-064124"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
    "payment_ref": "gw-late-1-064124",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a220e3-ad18-7747-bdd5-a7e73fea5da5 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "status": "expired",
  "expires_at": "2026-11-28T06:42:31.624Z",
  "payments": [
    {
      "ref": "gw-late-1-064124",
      "result": "refunded",
      "reason": "reservation was not active when payment arrived",
      "recorded_at": "2026-11-28T06:42:33.669Z"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-ad1b-7214-9981-4141190651da","type":"seats.held","occurred_at":"2026-11-28T06:42:01.627Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":5}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-ad1d-7472-9b4a-de22e466578b","type":"reservation.confirmed","occurred_at":"2026-11-28T06:42:01.629Z","version":1},"data":{"reservation_id":"01a220e3-ad18-7747-bdd5-a7e73fea5da5","showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":5}],"amount":150000,"expires_at":"2026-11-28T06:42:21.624Z"}}

event: reservation.payment_started
data: {"event":"reservation.payment_started","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e3-ad2e-7722-bec4-46cfdf19576e","type":"reservation.payment_started","occurred_at":"2026-11-28T06:42:01.646Z","version":2},"data":{"reservation_id":"01a220e3-ad18-7747-bdd5-a7e73fea5da5","expires_at":"2026-11-28T06:42:31.624Z"}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-2455-729e-854a-524713aca75c","type":"seats.released","occurred_at":"2026-11-28T06:42:32.149Z","version":3},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":3,"col":5}],"reason":"expired"}}

event: reservation.expired
data: {"event":"reservation.expired","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-2455-729e-854a-52484065b709","type":"reservation.expired","occurred_at":"2026-11-28T06:42:32.149Z","version":3},"data":{"reservation_id":"01a220e3-ad18-7747-bdd5-a7e73fea5da5"}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-2a47-7516-8ee7-ccb6d5c66bde","type":"reservation.payment_failed","occurred_at":"2026-11-28T06:42:33.671Z","version":4},"data":{"reservation_id":"01a220e3-ad18-7747-bdd5-a7e73fea5da5","payment_ref":"gw-late-1-064124","refund":{"amount":150000,"reason":"reservation was not active when payment arrived"}}}

```

The refund `reason` tells which actor ended the hold:

- `"hold expired before payment completed"`: the payment-service found the reservation still `paying` past its deadline and expired it itself (design §5.8 step 4). The `seats.released` and `reservation.payment_failed` events come from that call.
- `"reservation was not active when payment arrived"`: a reaper had already expired the reservation (`reservation.expired` arrived first), and the payment-service only recorded the refund (§5.8 step 5, D-021).

Both are 409 `PAYMENT_TOO_LATE`, and both record a `refunded` row in Postgres `payments`. A retry with the same `payment_ref` returns the stored body.

## 6. Paying without start, a second payment after a refund, a second payment after a sale

Payment does not require `/start`. Alice reserves and completes directly:

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":1,"col":6}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220e4-343e-7587-9b4d-70e3503d6f5d",
  "status": "pending",
  "seats": [
    {
      "row": 1,
      "col": 6
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T06:42:56.222Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220e4-343e-7587-9b4d-70e3503d6f5d/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-direct-064124"}' 
```
```
HTTP 200
{
  "reservation_id": "01a220e4-343e-7587-9b4d-70e3503d6f5d",
  "status": "paid",
  "payment_ref": "gw-direct-064124"
}
```

The gateway charges Alice a second time with a different reference. The second payment is recorded and refunded; the sale stands:

```sh
curl -X POST $BASE/api/payments/reservations/01a220e4-343e-7587-9b4d-70e3503d6f5d/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-double-064124"}' 
```
```
HTTP 409
{
  "code": "ALREADY_PAID",
  "message": "reservation is already paid",
  "details": {
    "reservation_id": "01a220e4-343e-7587-9b4d-70e3503d6f5d",
    "payment_ref": "gw-double-064124",
    "refund": {
      "amount": 150000,
      "reason": "reservation was already paid with another payment"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a220e4-343e-7587-9b4d-70e3503d6f5d -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e4-343e-7587-9b4d-70e3503d6f5d",
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "seats": [
    {
      "row": 1,
      "col": 6
    }
  ],
  "amount": 150000,
  "status": "sold",
  "expires_at": "2026-11-28T06:42:56.222Z",
  "payments": [
    {
      "ref": "gw-direct-064124",
      "result": "paid",
      "reason": null,
      "recorded_at": "2026-11-28T06:42:36.241Z"
    },
    {
      "ref": "gw-double-064124",
      "result": "refunded",
      "reason": "reservation was already paid with another payment",
      "recorded_at": "2026-11-28T06:42:36.258Z"
    }
  ]
}
```

A further payment for the reservation from section 5, which already ended with a refund, gets its own refund record:

```sh
curl -X POST $BASE/api/payments/reservations/01a220e3-ad18-7747-bdd5-a7e73fea5da5/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-2-064124"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
    "payment_ref": "gw-late-2-064124",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a220e3-ad18-7747-bdd5-a7e73fea5da5 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220e3-ad18-7747-bdd5-a7e73fea5da5",
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "status": "expired",
  "expires_at": "2026-11-28T06:42:31.624Z",
  "payments": [
    {
      "ref": "gw-late-1-064124",
      "result": "refunded",
      "reason": "reservation was not active when payment arrived",
      "recorded_at": "2026-11-28T06:42:33.669Z"
    },
    {
      "ref": "gw-late-2-064124",
      "result": "refunded",
      "reason": "reservation was not active when payment arrived",
      "recorded_at": "2026-11-28T06:42:36.286Z"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-3441-707f-8beb-648e0b477d88","type":"seats.held","occurred_at":"2026-11-28T06:42:36.225Z","version":1},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":1,"col":6}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-3443-71a8-bbe5-722e0da040eb","type":"reservation.confirmed","occurred_at":"2026-11-28T06:42:36.227Z","version":1},"data":{"reservation_id":"01a220e4-343e-7587-9b4d-70e3503d6f5d","showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":1,"col":6}],"amount":150000,"expires_at":"2026-11-28T06:42:56.222Z"}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-3454-7601-bba0-6c79c59a9261","type":"seats.sold","occurred_at":"2026-11-28T06:42:36.244Z","version":2},"data":{"showtime_id":"01a220e3-1bc2-7443-aa1a-bb018b91edfc","seats":[{"row":1,"col":6}]}}

event: reservation.paid
data: {"event":"reservation.paid","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-3454-7601-bba0-6c7a1d450e11","type":"reservation.paid","occurred_at":"2026-11-28T06:42:36.244Z","version":2},"data":{"reservation_id":"01a220e4-343e-7587-9b4d-70e3503d6f5d","payment_ref":"gw-direct-064124"}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-3463-71e1-ab6c-81c63f45cd43","type":"reservation.payment_failed","occurred_at":"2026-11-28T06:42:36.259Z","version":3},"data":{"reservation_id":"01a220e4-343e-7587-9b4d-70e3503d6f5d","payment_ref":"gw-double-064124","refund":{"amount":150000,"reason":"reservation was already paid with another payment"}}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a220e3-1bc2-7443-aa1a-bb018b91edfc","meta":{"event_id":"01a220e4-347f-751a-a8a5-3d83cede01e5","type":"reservation.payment_failed","occurred_at":"2026-11-28T06:42:36.287Z","version":5},"data":{"reservation_id":"01a220e3-ad18-7747-bdd5-a7e73fea5da5","payment_ref":"gw-late-2-064124","refund":{"amount":150000,"reason":"reservation was not active when payment arrived"}}}

```

## 7. Other failure paths

Missing identity, invalid seats and an unknown showtime:

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -d '{"seats":[{"row":1,"col":1}]}' 
```
```
HTTP 401
{
  "code": "USER_REQUIRED",
  "message": "X-User-Id header is required",
  "details": {}
}
```

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":9,"col":9}]}' 
```
```
HTTP 400
{
  "code": "INVALID_SEATS",
  "message": "seat is outside the hall",
  "details": {
    "seat": {
      "row": 9,
      "col": 9
    },
    "rows": 4,
    "cols": 6
  }
}
```

```sh
curl $BASE/api/tickets/showtimes/00000000-0000-0000-0000-000000000000/seats 
```
```
HTTP 404
{
  "code": "SHOWTIME_NOT_FOUND",
  "message": "showtime not found",
  "details": {
    "showtime_id": "00000000-0000-0000-0000-000000000000"
  }
}
```

## 8. SSE reconnect

Alice's SSE connection drops. While she is disconnected, Bob reserves a seat. Alice reconnects. **The missed `seats.held` is not replayed.** Alice must re-fetch the seat map (and her reservation, if she has one) to catch up.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":1,"col":2}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220e4-407f-77f0-85bf-5a56ff1e5408",
  "status": "pending",
  "seats": [
    {
      "row": 1,
      "col": 2
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T06:42:59.359Z"
}
```

After reconnecting, Alice re-fetches the seat map. Seat (1, 2) is `held`, although she never received an event for it:

```sh
curl $BASE/api/tickets/showtimes/01a220e3-1bc2-7443-aa1a-bb018b91edfc/seats 
```
```
HTTP 200
{
  "showtime_id": "01a220e3-1bc2-7443-aa1a-bb018b91edfc",
  "title": "Happy path",
  "hall": "Hall 1",
  "rows": 4,
  "cols": 6,
  "price": 150000,
  "seats": [
    {
      "row": 1,
      "col": 1,
      "state": "available"
    },
    {
      "row": 1,
      "col": 2,
      "state": "held"
    },
    {
      "row": 1,
      "col": 3,
      "state": "available"
    },
    {
      "row": 1,
      "col": 4,
      "state": "available"
    },
    {
      "row": 1,
      "col": 5,
      "state": "available"
    },
    {
      "row": 1,
      "col": 6,
      "state": "sold"
    },
    {
      "row": 2,
      "col": 1,
      "state": "available"
    },
    {
      "row": 2,
      "col": 2,
      "state": "available"
    },
    {
      "row": 2,
      "col": 3,
      "state": "sold"
    },
    {
      "row": 2,
      "col": 4,
      "state": "sold"
    },
    {
      "row": 2,
      "col": 5,
      "state": "available"
    },
    {
      "row": 2,
      "col": 6,
      "state": "available"
    },
    {
      "row": 3,
      "col": 1,
      "state": "available"
    },
    {
      "row": 3,
      "col": 2,
      "state": "available"
    },
    {
      "row": 3,
      "col": 3,
      "state": "available"
    },
    {
      "row": 3,
      "col": 4,
      "state": "available"
    },
    {
      "row": 3,
      "col": 5,
      "state": "available"
    },
    {
      "row": 3,
      "col": 6,
      "state": "available"
    },
    {
      "row": 4,
      "col": 1,
      "state": "available"
    },
    {
      "row": 4,
      "col": 2,
      "state": "available"
    },
    {
      "row": 4,
      "col": 3,
      "state": "available"
    },
    {
      "row": 4,
      "col": 4,
      "state": "available"
    },
    {
      "row": 4,
      "col": 5,
      "state": "available"
    },
    {
      "row": 4,
      "col": 6,
      "state": "available"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

```

The reconnected stream starts empty apart from the `retry:` hint: the event published while Alice was offline is gone.

Client reconnect checklist:

1. Reconnect to `/sse`. The gateway sends `retry: 3000`, so browsers reconnect after 3 s.
2. `GET /api/tickets/showtimes/{id}/seats` and replace the whole map.
3. `GET /api/tickets/reservations/{id}` for your active reservation and replace its state and `expires_at`.
4. Resume applying events, dropping any whose `meta.version` is lower than what you have.
