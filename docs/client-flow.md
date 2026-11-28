# Client flow: a full purchase with curl and an SSE listener

There is no frontend. This walkthrough is the reference for client developers. **Every request, response and SSE frame below was captured from the running stack** by `scripts/capture-client-flow.sh` on 2026-11-28T05:40:05Z. Nothing was written by hand except the prose. Ids and timestamps are real.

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
4. **Use `meta.version`** to drop stale events: ignore a `reservation.*` event whose version is lower than the reservation version you already have. In rare races the same event can arrive twice, with different `event_id`s but the same `event` and `meta.version` (R-31): treat a repeat of that pair as a duplicate.
5. **The seat map is a view.** It can be a few milliseconds stale. Only `POST /reservations` decides; a 409 `SEATS_UNAVAILABLE` is the authoritative answer.
6. **202 pending** means the seats are locked to you. `reservation.confirmed` means the hold is also on its way to Postgres. You may pay as soon as you have the 202. Waiting for `reservation.confirmed`, or polling `GET /reservations/{id}`, is recommended. `POST /start` is optional: it only extends the deadline once (section 6 shows a payment without it).
7. **Every `payment_ref` is recorded exactly once.** A repeated ref replays its stored answer. A new ref for a reservation that has ended, or that is already paid, is recorded as a refund and gets its own `reservation.payment_failed`.
8. Timestamps are ISO-8601 UTC. Money is an integer in the smallest currency unit.

## 1. Happy path: reserve, pay, sold

An admin creates a showtime whose sale is already open. The loader opens it within about a second.

```sh
curl -X POST $BASE/api/admin/showtimes -H 'Content-Type: application/json' -d '{"title":"Happy path","hall":"Hall 1","rows":4,"cols":6,"price":150000,"sale_opens_at":"2026-11-28T05:40:04Z"}' 
```
```
HTTP 201
{
  "id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
  "title": "Happy path",
  "hall": "Hall 1",
  "rows": 4,
  "cols": 6,
  "price": 150000,
  "sale_opens_at": "2026-11-28T05:40:04.000Z",
  "status": "scheduled",
  "created_at": "2026-11-28T05:40:05.913Z",
  "updated_at": "2026-11-28T05:40:05.913Z"
}
```

Alice and Bob each open an SSE connection (shown at the end of the section). Alice loads the seat map:

```sh
curl $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/seats 
```
```
HTTP 200
{
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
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
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":2,"col":3},{"row":2,"col":4}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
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
  "expires_at": "2026-11-28T05:40:28.262Z"
}
```

Alice polls her reservation (the alternative to waiting for `reservation.confirmed`):

```sh
curl $BASE/api/tickets/reservations/01a220ab-03c6-7627-8b8e-67e0325cb5ce -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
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
  "expires_at": "2026-11-28T05:40:28.262Z",
  "payments": []
}
```

Alice starts the payment. The deadline is extended once, by `PAYMENT_EXTENSION_SECONDS`. Repeating the call returns the same deadline.

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-03c6-7627-8b8e-67e0325cb5ce/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
  "status": "paying",
  "amount": 300000,
  "expires_at": "2026-11-28T05:40:38.262Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-03c6-7627-8b8e-67e0325cb5ce/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
  "status": "paying",
  "amount": 300000,
  "expires_at": "2026-11-28T05:40:38.262Z"
}
```

The gateway reports the money as taken, and the client completes the payment. Repeating it with the same `payment_ref` is idempotent.

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-03c6-7627-8b8e-67e0325cb5ce/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1-054005"}' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
  "status": "paid",
  "payment_ref": "gw-happy-1-054005"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-03c6-7627-8b8e-67e0325cb5ce/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1-054005"}' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
  "status": "paid",
  "payment_ref": "gw-happy-1-054005"
}
```

```sh
curl $BASE/api/tickets/reservations/01a220ab-03c6-7627-8b8e-67e0325cb5ce -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-03c6-7627-8b8e-67e0325cb5ce",
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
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
  "expires_at": "2026-11-28T05:40:38.262Z",
  "payments": [
    {
      "ref": "gw-happy-1-054005",
      "result": "paid",
      "reason": null,
      "recorded_at": "2026-11-28T05:40:08.849Z"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-03d6-7087-b012-6ddc0b91b567","type":"seats.held","occurred_at":"2026-11-28T05:40:08.278Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-03e0-765a-a353-5295fbf49817","type":"reservation.confirmed","occurred_at":"2026-11-28T05:40:08.288Z","version":1},"data":{"reservation_id":"01a220ab-03c6-7627-8b8e-67e0325cb5ce","showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":2,"col":3},{"row":2,"col":4}],"amount":300000,"expires_at":"2026-11-28T05:40:28.262Z"}}

event: reservation.payment_started
data: {"event":"reservation.payment_started","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-05f4-7285-96e4-87d4d5ce367a","type":"reservation.payment_started","occurred_at":"2026-11-28T05:40:08.820Z","version":2},"data":{"reservation_id":"01a220ab-03c6-7627-8b8e-67e0325cb5ce","expires_at":"2026-11-28T05:40:38.262Z"}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-0618-74be-ac80-e1c37ff5884e","type":"seats.sold","occurred_at":"2026-11-28T05:40:08.856Z","version":3},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: reservation.paid
data: {"event":"reservation.paid","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-0618-74be-ac80-e1c4a5d9bcb6","type":"reservation.paid","occurred_at":"2026-11-28T05:40:08.856Z","version":3},"data":{"reservation_id":"01a220ab-03c6-7627-8b8e-67e0325cb5ce","payment_ref":"gw-happy-1-054005"}}

```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-03d6-7087-b012-6ddc0b91b567","type":"seats.held","occurred_at":"2026-11-28T05:40:08.278Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-0618-74be-ac80-e1c37ff5884e","type":"seats.sold","occurred_at":"2026-11-28T05:40:08.856Z","version":3},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

```

Bob receives only the broadcast `seats.*` events. The `reservation.*` events reach Alice alone.

## 2. Seat conflict

Bob tries to buy a seat Alice already bought, then two seats where one is free and one is sold. The whole request fails, `details.seat` names the first seat that failed, and nothing is held.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":3}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":5},{"row":2,"col":4}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220ab-1047-701a-ae1f-a320bd49e71d",
  "status": "pending",
  "seats": [
    {
      "row": 4,
      "col": 1
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T05:40:31.464Z"
}
```

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}' 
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
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-104b-73d2-8eee-c1cd848ab272","type":"seats.held","occurred_at":"2026-11-28T05:40:11.467Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":4,"col":1}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-104f-7422-bba4-67e425160553","type":"reservation.confirmed","occurred_at":"2026-11-28T05:40:11.471Z","version":1},"data":{"reservation_id":"01a220ab-1047-701a-ae1f-a320bd49e71d","showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":4,"col":1}],"amount":150000,"expires_at":"2026-11-28T05:40:31.464Z"}}

```

Only the successful reservation produced events. Failed reservations publish nothing.

## 3. Cancel

Bob cancels the hold from the double click. Cancel is allowed only while the reservation is `held`, and only by its owner. Another user gets 404.

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a220ab-1047-701a-ae1f-a320bd49e71d -H 'X-User-Id: alice' 
```
```
HTTP 404
{
  "code": "RESERVATION_NOT_FOUND",
  "message": "reservation not found",
  "details": {
    "reservation_id": "01a220ab-1047-701a-ae1f-a320bd49e71d"
  }
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a220ab-1047-701a-ae1f-a320bd49e71d -H 'X-User-Id: bob' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-1047-701a-ae1f-a320bd49e71d",
  "status": "cancelled"
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a220ab-1047-701a-ae1f-a320bd49e71d -H 'X-User-Id: bob' 
```
```
HTTP 409
{
  "code": "RESERVATION_NOT_CANCELLABLE",
  "message": "only a held reservation can be cancelled",
  "details": {
    "reservation_id": "01a220ab-1047-701a-ae1f-a320bd49e71d",
    "status": "cancelled"
  }
}
```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-1a4b-70a3-a3e2-bff2b084cae3","type":"seats.released","occurred_at":"2026-11-28T05:40:14.027Z","version":2},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":4,"col":1}],"reason":"cancelled"}}

```

## 4. Hold expiry

Alice reserves and does nothing. After `HOLD_SECONDS` (20 s) a reaper expires the hold and releases the seats.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":1},{"row":3,"col":2}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220ab-281b-7269-ba7e-bd38fbadceb7",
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
  "expires_at": "2026-11-28T05:40:37.563Z"
}
```

About 23 s later:

```sh
curl $BASE/api/tickets/reservations/01a220ab-281b-7269-ba7e-bd38fbadceb7 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-281b-7269-ba7e-bd38fbadceb7",
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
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
  "expires_at": "2026-11-28T05:40:37.563Z",
  "payments": []
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-281b-7269-ba7e-bd38fbadceb7/start -H 'X-User-Id: alice' 
```
```
HTTP 409
{
  "code": "RESERVATION_NOT_ACTIVE",
  "message": "reservation is no longer active",
  "details": {
    "reservation_id": "01a220ab-281b-7269-ba7e-bd38fbadceb7",
    "status": "expired"
  }
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-2821-75a6-94da-40de11c9568b","type":"seats.held","occurred_at":"2026-11-28T05:40:17.569Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":1},{"row":3,"col":2}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-2825-7281-9d46-0740aee85be8","type":"reservation.confirmed","occurred_at":"2026-11-28T05:40:17.573Z","version":1},"data":{"reservation_id":"01a220ab-281b-7269-ba7e-bd38fbadceb7","showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":1},{"row":3,"col":2}],"amount":300000,"expires_at":"2026-11-28T05:40:37.563Z"}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-7774-73b5-8aae-b24c5bd58a3d","type":"seats.released","occurred_at":"2026-11-28T05:40:37.876Z","version":2},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":1},{"row":3,"col":2}],"reason":"expired"}}

event: reservation.expired
data: {"event":"reservation.expired","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-7774-73b5-8aae-b24da7b2ef33","type":"reservation.expired","occurred_at":"2026-11-28T05:40:37.876Z","version":2},"data":{"reservation_id":"01a220ab-281b-7269-ba7e-bd38fbadceb7"}}

```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-2821-75a6-94da-40de11c9568b","type":"seats.held","occurred_at":"2026-11-28T05:40:17.569Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":1},{"row":3,"col":2}]}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-7774-73b5-8aae-b24c5bd58a3d","type":"seats.released","occurred_at":"2026-11-28T05:40:37.876Z","version":2},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":1},{"row":3,"col":2}],"reason":"expired"}}

```

## 5. Late payment with refund

Alice reserves and starts the payment, but the gateway answers after the extended deadline (hold + 10 s). The money is recorded for refund, the seats are released, and the response is 409 `PAYMENT_TOO_LATE` with a refund block.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":5}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
  "status": "pending",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T05:41:03.132Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-8bfc-756f-930a-abb205086874/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
  "status": "paying",
  "amount": 150000,
  "expires_at": "2026-11-28T05:41:13.132Z"
}
```

About 32 s later, after the deadline:

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-8bfc-756f-930a-abb205086874/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1-054005"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
    "payment_ref": "gw-late-1-054005",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-8bfc-756f-930a-abb205086874/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1-054005"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
    "payment_ref": "gw-late-1-054005",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a220ab-8bfc-756f-930a-abb205086874 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "status": "expired",
  "expires_at": "2026-11-28T05:41:13.132Z",
  "payments": [
    {
      "ref": "gw-late-1-054005",
      "result": "refunded",
      "reason": "reservation was not active when payment arrived",
      "recorded_at": "2026-11-28T05:41:15.176Z"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-8c00-7712-a1e3-952f532636a0","type":"seats.held","occurred_at":"2026-11-28T05:40:43.136Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":5}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-8c01-73d5-83ea-d49edcc23a9c","type":"reservation.confirmed","occurred_at":"2026-11-28T05:40:43.137Z","version":1},"data":{"reservation_id":"01a220ab-8bfc-756f-930a-abb205086874","showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":5}],"amount":150000,"expires_at":"2026-11-28T05:41:03.132Z"}}

event: reservation.payment_started
data: {"event":"reservation.payment_started","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ab-8c12-71a9-ba8a-7f51a38256be","type":"reservation.payment_started","occurred_at":"2026-11-28T05:40:43.154Z","version":2},"data":{"reservation_id":"01a220ab-8bfc-756f-930a-abb205086874","expires_at":"2026-11-28T05:41:13.132Z"}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-01a4-717b-87e8-8cac6329c9bf","type":"seats.released","occurred_at":"2026-11-28T05:41:13.252Z","version":3},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":3,"col":5}],"reason":"expired"}}

event: reservation.expired
data: {"event":"reservation.expired","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-01a4-717b-87e8-8cadbba108fc","type":"reservation.expired","occurred_at":"2026-11-28T05:41:13.252Z","version":3},"data":{"reservation_id":"01a220ab-8bfc-756f-930a-abb205086874"}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-092a-70e8-8193-df5e7ca61b4c","type":"reservation.payment_failed","occurred_at":"2026-11-28T05:41:15.178Z","version":4},"data":{"reservation_id":"01a220ab-8bfc-756f-930a-abb205086874","payment_ref":"gw-late-1-054005","refund":{"amount":150000,"reason":"reservation was not active when payment arrived"}}}

```

The refund `reason` tells which actor ended the hold:

- `"hold expired before payment completed"`: the payment-service found the reservation still `paying` past its deadline and expired it itself (design §5.8 step 4). The `seats.released` and `reservation.payment_failed` events come from that call.
- `"reservation was not active when payment arrived"`: a reaper had already expired the reservation (`reservation.expired` arrived first), and the payment-service only recorded the refund (§5.8 step 5, D-021).

Both are 409 `PAYMENT_TOO_LATE`, and both record a `refunded` row in Postgres `payments`. A retry with the same `payment_ref` returns the stored body.

## 6. Paying without start, a second payment after a refund, a second payment after a sale

Payment does not require `/start`. Alice reserves and completes directly:

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":1,"col":6}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220ac-1323-77cb-933e-0fdc1027e6e1",
  "status": "pending",
  "seats": [
    {
      "row": 1,
      "col": 6
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T05:41:37.731Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a220ac-1323-77cb-933e-0fdc1027e6e1/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-direct-054005"}' 
```
```
HTTP 200
{
  "reservation_id": "01a220ac-1323-77cb-933e-0fdc1027e6e1",
  "status": "paid",
  "payment_ref": "gw-direct-054005"
}
```

The gateway charges Alice a second time with a different reference. The second payment is recorded and refunded; the sale stands:

```sh
curl -X POST $BASE/api/payments/reservations/01a220ac-1323-77cb-933e-0fdc1027e6e1/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-double-054005"}' 
```
```
HTTP 409
{
  "code": "ALREADY_PAID",
  "message": "reservation is already paid",
  "details": {
    "reservation_id": "01a220ac-1323-77cb-933e-0fdc1027e6e1",
    "payment_ref": "gw-double-054005",
    "refund": {
      "amount": 150000,
      "reason": "reservation was already paid with another payment"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a220ac-1323-77cb-933e-0fdc1027e6e1 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ac-1323-77cb-933e-0fdc1027e6e1",
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
  "seats": [
    {
      "row": 1,
      "col": 6
    }
  ],
  "amount": 150000,
  "status": "sold",
  "expires_at": "2026-11-28T05:41:37.731Z",
  "payments": [
    {
      "ref": "gw-direct-054005",
      "result": "paid",
      "reason": null,
      "recorded_at": "2026-11-28T05:41:17.750Z"
    },
    {
      "ref": "gw-double-054005",
      "result": "refunded",
      "reason": "reservation was already paid with another payment",
      "recorded_at": "2026-11-28T05:41:17.768Z"
    }
  ]
}
```

A further payment for the reservation from section 5, which already ended with a refund, gets its own refund record:

```sh
curl -X POST $BASE/api/payments/reservations/01a220ab-8bfc-756f-930a-abb205086874/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-2-054005"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
    "payment_ref": "gw-late-2-054005",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a220ab-8bfc-756f-930a-abb205086874 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a220ab-8bfc-756f-930a-abb205086874",
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "status": "expired",
  "expires_at": "2026-11-28T05:41:13.132Z",
  "payments": [
    {
      "ref": "gw-late-1-054005",
      "result": "refunded",
      "reason": "reservation was not active when payment arrived",
      "recorded_at": "2026-11-28T05:41:15.176Z"
    },
    {
      "ref": "gw-late-2-054005",
      "result": "refunded",
      "reason": "reservation was not active when payment arrived",
      "recorded_at": "2026-11-28T05:41:17.795Z"
    }
  ]
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-1326-70eb-9c86-08e0cec1b3c0","type":"seats.held","occurred_at":"2026-11-28T05:41:17.734Z","version":1},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":1,"col":6}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-1327-772a-987c-523f3f88aa96","type":"reservation.confirmed","occurred_at":"2026-11-28T05:41:17.735Z","version":1},"data":{"reservation_id":"01a220ac-1323-77cb-933e-0fdc1027e6e1","showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":1,"col":6}],"amount":150000,"expires_at":"2026-11-28T05:41:37.731Z"}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-133a-761c-8c90-f2d6ddff9293","type":"seats.sold","occurred_at":"2026-11-28T05:41:17.754Z","version":2},"data":{"showtime_id":"01a220aa-fa99-750b-ad0b-9561ec50da5d","seats":[{"row":1,"col":6}]}}

event: reservation.paid
data: {"event":"reservation.paid","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-133a-761c-8c90-f2d7a3428a37","type":"reservation.paid","occurred_at":"2026-11-28T05:41:17.754Z","version":2},"data":{"reservation_id":"01a220ac-1323-77cb-933e-0fdc1027e6e1","payment_ref":"gw-direct-054005"}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-134a-72f6-8858-d1a0f08b9c63","type":"reservation.payment_failed","occurred_at":"2026-11-28T05:41:17.770Z","version":3},"data":{"reservation_id":"01a220ac-1323-77cb-933e-0fdc1027e6e1","payment_ref":"gw-double-054005","refund":{"amount":150000,"reason":"reservation was already paid with another payment"}}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a220aa-fa99-750b-ad0b-9561ec50da5d","meta":{"event_id":"01a220ac-1364-7674-b87a-62a12a2637ad","type":"reservation.payment_failed","occurred_at":"2026-11-28T05:41:17.796Z","version":5},"data":{"reservation_id":"01a220ab-8bfc-756f-930a-abb205086874","payment_ref":"gw-late-2-054005","refund":{"amount":150000,"reason":"reservation was not active when payment arrived"}}}

```

## 7. Other failure paths

Missing identity, invalid seats and an unknown showtime:

```sh
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -d '{"seats":[{"row":1,"col":1}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":9,"col":9}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":1,"col":2}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a220ac-1f64-7461-890b-16efb910f4f4",
  "status": "pending",
  "seats": [
    {
      "row": 1,
      "col": 2
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T05:41:40.868Z"
}
```

After reconnecting, Alice re-fetches the seat map. Seat (1, 2) is `held`, although she never received an event for it:

```sh
curl $BASE/api/tickets/showtimes/01a220aa-fa99-750b-ad0b-9561ec50da5d/seats 
```
```
HTTP 200
{
  "showtime_id": "01a220aa-fa99-750b-ad0b-9561ec50da5d",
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
