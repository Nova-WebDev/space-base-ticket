# Client flow: a full purchase with curl and an SSE listener

There is no frontend. This walkthrough is the reference for client developers. **Every request, response and SSE frame below was captured from the running stack** by `scripts/capture-client-flow.sh` on 2026-11-28T04:26:38Z. Nothing was written by hand except the prose. Ids and timestamps are real.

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
3. **SSE delivery is at most once.** Redis pub/sub drops anything published while you are disconnected, and the gateway does not replay. **After every (re)connect, re-fetch the seat map and your reservation.** Section 7 shows a missed event.
4. **Use `meta.version`** to drop stale events: ignore a `reservation.*` event whose version is lower than the reservation version you already have.
5. **The seat map is a view.** It can be a few milliseconds stale. Only `POST /reservations` decides; a 409 `SEATS_UNAVAILABLE` is the authoritative answer.
6. **202 pending** means the seats are locked to you. `reservation.confirmed` means the hold is also on its way to Postgres. You may start payment as soon as you have the 202. Waiting for `reservation.confirmed`, or polling `GET /reservations/{id}`, is recommended.
7. Timestamps are ISO-8601 UTC. Money is an integer in the smallest currency unit.

## 1. Happy path: reserve, pay, sold

An admin creates a showtime whose sale is already open. The loader opens it within about a second.

```sh
curl -X POST $BASE/api/admin/showtimes -H 'Content-Type: application/json' -d '{"title":"Happy path","hall":"Hall 1","rows":4,"cols":6,"price":150000,"sale_opens_at":"2026-11-28T04:26:37Z"}' 
```
```
HTTP 201
{
  "id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
  "title": "Happy path",
  "hall": "Hall 1",
  "rows": 4,
  "cols": 6,
  "price": 150000,
  "sale_opens_at": "2026-11-28T04:26:37.000Z",
  "status": "scheduled",
  "created_at": "2026-11-28T04:26:38.429Z",
  "updated_at": "2026-11-28T04:26:38.429Z"
}
```

Alice and Bob each open an SSE connection (shown at the end of the section). Alice loads the seat map:

```sh
curl $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/seats 
```
```
HTTP 200
{
  "showtime_id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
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
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":2,"col":3},{"row":2,"col":4}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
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
  "expires_at": "2026-11-28T04:27:00.751Z"
}
```

Alice polls her reservation (the alternative to waiting for `reservation.confirmed`):

```sh
curl $BASE/api/tickets/reservations/01a22067-c2ef-73f0-b240-1e3ae614438f -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
  "showtime_id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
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
  "expires_at": "2026-11-28T04:27:00.751Z",
  "payment": null
}
```

Alice starts the payment. The deadline is extended once, by `PAYMENT_EXTENSION_SECONDS`. Repeating the call returns the same deadline.

```sh
curl -X POST $BASE/api/payments/reservations/01a22067-c2ef-73f0-b240-1e3ae614438f/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
  "status": "paying",
  "amount": 300000,
  "expires_at": "2026-11-28T04:27:10.751Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a22067-c2ef-73f0-b240-1e3ae614438f/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
  "status": "paying",
  "amount": 300000,
  "expires_at": "2026-11-28T04:27:10.751Z"
}
```

The gateway reports the money as taken, and the client completes the payment. Repeating it with the same `payment_ref` is idempotent.

```sh
curl -X POST $BASE/api/payments/reservations/01a22067-c2ef-73f0-b240-1e3ae614438f/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1"}' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
  "status": "paid",
  "payment_ref": "gw-happy-1"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a22067-c2ef-73f0-b240-1e3ae614438f/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1"}' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
  "status": "paid",
  "payment_ref": "gw-happy-1"
}
```

```sh
curl $BASE/api/tickets/reservations/01a22067-c2ef-73f0-b240-1e3ae614438f -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-c2ef-73f0-b240-1e3ae614438f",
  "showtime_id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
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
  "expires_at": "2026-11-28T04:27:10.751Z",
  "payment": {
    "ref": "gw-happy-1",
    "result": "paid",
    "reason": null
  }
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c300-7150-8e89-3d50832693ec","type":"seats.held","occurred_at":"2026-11-28T04:26:40.768Z","version":1},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c30b-70af-98ca-6ad5f8aebfdc","type":"reservation.confirmed","occurred_at":"2026-11-28T04:26:40.779Z","version":1},"data":{"reservation_id":"01a22067-c2ef-73f0-b240-1e3ae614438f","showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":2,"col":3},{"row":2,"col":4}],"amount":300000,"expires_at":"2026-11-28T04:27:00.751Z"}}

event: reservation.payment_started
data: {"event":"reservation.payment_started","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c51e-71ed-8b2f-f60610331c20","type":"reservation.payment_started","occurred_at":"2026-11-28T04:26:41.310Z","version":2},"data":{"reservation_id":"01a22067-c2ef-73f0-b240-1e3ae614438f","expires_at":"2026-11-28T04:27:10.751Z"}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c540-7634-b2bd-aa3eb8b94bfe","type":"seats.sold","occurred_at":"2026-11-28T04:26:41.344Z","version":3},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: reservation.paid
data: {"event":"reservation.paid","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c540-7634-b2bd-aa3fffb07bf0","type":"reservation.paid","occurred_at":"2026-11-28T04:26:41.344Z","version":3},"data":{"reservation_id":"01a22067-c2ef-73f0-b240-1e3ae614438f","payment_ref":"gw-happy-1"}}

```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c300-7150-8e89-3d50832693ec","type":"seats.held","occurred_at":"2026-11-28T04:26:40.768Z","version":1},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

event: seats.sold
data: {"event":"seats.sold","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-c540-7634-b2bd-aa3eb8b94bfe","type":"seats.sold","occurred_at":"2026-11-28T04:26:41.344Z","version":3},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":2,"col":3},{"row":2,"col":4}]}}

```

Bob receives only the broadcast `seats.*` events. The `reservation.*` events reach Alice alone.

## 2. Seat conflict

Bob tries to buy a seat Alice already bought, then two seats where one is free and one is sold. The whole request fails, `details.seat` names the first seat that failed, and nothing is held.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":3}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":5},{"row":2,"col":4}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a22067-cf61-72ce-be14-abaccfdeeb83",
  "status": "pending",
  "seats": [
    {
      "row": 4,
      "col": 1
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T04:27:03.937Z"
}
```

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}' 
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
data: {"event":"seats.held","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-cf65-76f8-83b9-eddfd96e7023","type":"seats.held","occurred_at":"2026-11-28T04:26:43.941Z","version":1},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":4,"col":1}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-cf69-7189-b2cd-d11dd6f7accb","type":"reservation.confirmed","occurred_at":"2026-11-28T04:26:43.945Z","version":1},"data":{"reservation_id":"01a22067-cf61-72ce-be14-abaccfdeeb83","showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":4,"col":1}],"amount":150000,"expires_at":"2026-11-28T04:27:03.937Z"}}

```

Only the successful reservation produced events. Failed reservations publish nothing.

## 3. Cancel

Bob cancels the hold from the double click. Cancel is allowed only while the reservation is `held`, and only by its owner. Another user gets 404.

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a22067-cf61-72ce-be14-abaccfdeeb83 -H 'X-User-Id: alice' 
```
```
HTTP 404
{
  "code": "RESERVATION_NOT_FOUND",
  "message": "reservation not found",
  "details": {
    "reservation_id": "01a22067-cf61-72ce-be14-abaccfdeeb83"
  }
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a22067-cf61-72ce-be14-abaccfdeeb83 -H 'X-User-Id: bob' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-cf61-72ce-be14-abaccfdeeb83",
  "status": "cancelled"
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a22067-cf61-72ce-be14-abaccfdeeb83 -H 'X-User-Id: bob' 
```
```
HTTP 409
{
  "code": "RESERVATION_NOT_CANCELLABLE",
  "message": "only a held reservation can be cancelled",
  "details": {
    "reservation_id": "01a22067-cf61-72ce-be14-abaccfdeeb83",
    "status": "cancelled"
  }
}
```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-d962-75da-b838-6e9f0d0ad688","type":"seats.released","occurred_at":"2026-11-28T04:26:46.498Z","version":2},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":4,"col":1}],"reason":"cancelled"}}

```

## 4. Hold expiry

Alice reserves and does nothing. After `HOLD_SECONDS` (20 s) a reaper expires the hold and releases the seats.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":1},{"row":3,"col":2}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a22067-e734-715c-90d1-25580b4d919c",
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
  "expires_at": "2026-11-28T04:27:10.036Z"
}
```

About 23 s later:

```sh
curl $BASE/api/tickets/reservations/01a22067-e734-715c-90d1-25580b4d919c -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22067-e734-715c-90d1-25580b4d919c",
  "showtime_id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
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
  "expires_at": "2026-11-28T04:27:10.036Z",
  "payment": null
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a22067-e734-715c-90d1-25580b4d919c/start -H 'X-User-Id: alice' 
```
```
HTTP 409
{
  "code": "RESERVATION_NOT_ACTIVE",
  "message": "reservation is no longer active",
  "details": {
    "reservation_id": "01a22067-e734-715c-90d1-25580b4d919c",
    "status": "expired"
  }
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-e739-7067-b0fb-1ee852d099e7","type":"seats.held","occurred_at":"2026-11-28T04:26:50.041Z","version":1},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":1},{"row":3,"col":2}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-e73e-7494-8ef7-97ff21d2365e","type":"reservation.confirmed","occurred_at":"2026-11-28T04:26:50.046Z","version":1},"data":{"reservation_id":"01a22067-e734-715c-90d1-25580b4d919c","showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":1},{"row":3,"col":2}],"amount":300000,"expires_at":"2026-11-28T04:27:10.036Z"}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-36b0-714e-99f3-75b0e7439708","type":"seats.released","occurred_at":"2026-11-28T04:27:10.384Z","version":2},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":1},{"row":3,"col":2}],"reason":"expired"}}

event: reservation.expired
data: {"event":"reservation.expired","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-36b0-714e-99f3-75b1dc0ebf89","type":"reservation.expired","occurred_at":"2026-11-28T04:27:10.384Z","version":2},"data":{"reservation_id":"01a22067-e734-715c-90d1-25580b4d919c"}}

```

SSE frames received by **bob** (`curl -N -b "access_token=$BOB_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22067-e739-7067-b0fb-1ee852d099e7","type":"seats.held","occurred_at":"2026-11-28T04:26:50.041Z","version":1},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":1},{"row":3,"col":2}]}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-36b0-714e-99f3-75b0e7439708","type":"seats.released","occurred_at":"2026-11-28T04:27:10.384Z","version":2},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":1},{"row":3,"col":2}],"reason":"expired"}}

```

## 5. Late payment with refund

Alice reserves and starts the payment, but the gateway answers after the extended deadline (hold + 10 s). The money is recorded for refund, the seats are released, and the response is 409 `PAYMENT_TOO_LATE` with a refund block.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":5}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a22068-4b13-71b2-9f0b-d6695af321f7",
  "status": "pending",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T04:27:35.603Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a22068-4b13-71b2-9f0b-d6695af321f7/start -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22068-4b13-71b2-9f0b-d6695af321f7",
  "status": "paying",
  "amount": 150000,
  "expires_at": "2026-11-28T04:27:45.603Z"
}
```

About 32 s later, after the deadline:

```sh
curl -X POST $BASE/api/payments/reservations/01a22068-4b13-71b2-9f0b-d6695af321f7/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a22068-4b13-71b2-9f0b-d6695af321f7",
    "payment_ref": "gw-late-1",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a22068-4b13-71b2-9f0b-d6695af321f7/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_TOO_LATE",
  "message": "payment arrived after the reservation ended; it will be refunded",
  "details": {
    "reservation_id": "01a22068-4b13-71b2-9f0b-d6695af321f7",
    "payment_ref": "gw-late-1",
    "refund": {
      "amount": 150000,
      "reason": "reservation was not active when payment arrived"
    }
  }
}
```

```sh
curl $BASE/api/tickets/reservations/01a22068-4b13-71b2-9f0b-d6695af321f7 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22068-4b13-71b2-9f0b-d6695af321f7",
  "showtime_id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
  "seats": [
    {
      "row": 3,
      "col": 5
    }
  ],
  "amount": 150000,
  "status": "expired",
  "expires_at": "2026-11-28T04:27:45.603Z",
  "payment": {
    "ref": "gw-late-1",
    "result": "refunded",
    "reason": "reservation was not active when payment arrived"
  }
}
```

SSE frames received by **alice** (`curl -N -b "access_token=$ALICE_TOKEN" $BASE/sse`), in arrival order:

```
retry: 3000

event: seats.held
data: {"event":"seats.held","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-4b16-7256-8a3e-f88a7870bd52","type":"seats.held","occurred_at":"2026-11-28T04:27:15.606Z","version":1},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":5}]}}

event: reservation.confirmed
data: {"event":"reservation.confirmed","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-4b18-74d8-932a-47d62d516883","type":"reservation.confirmed","occurred_at":"2026-11-28T04:27:15.608Z","version":1},"data":{"reservation_id":"01a22068-4b13-71b2-9f0b-d6695af321f7","showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":5}],"amount":150000,"expires_at":"2026-11-28T04:27:35.603Z"}}

event: reservation.payment_started
data: {"event":"reservation.payment_started","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-4b2c-7473-9538-7caa4feae2a4","type":"reservation.payment_started","occurred_at":"2026-11-28T04:27:15.628Z","version":2},"data":{"reservation_id":"01a22068-4b13-71b2-9f0b-d6695af321f7","expires_at":"2026-11-28T04:27:45.603Z"}}

event: seats.released
data: {"event":"seats.released","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-c2d6-776e-ab2e-49ed9a919958","type":"seats.released","occurred_at":"2026-11-28T04:27:46.262Z","version":3},"data":{"showtime_id":"01a22067-b9dd-7376-b78e-4f99bfe312c9","seats":[{"row":3,"col":5}],"reason":"expired"}}

event: reservation.expired
data: {"event":"reservation.expired","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-c2d6-776e-ab2e-49ee847ed4cb","type":"reservation.expired","occurred_at":"2026-11-28T04:27:46.262Z","version":3},"data":{"reservation_id":"01a22068-4b13-71b2-9f0b-d6695af321f7"}}

event: reservation.payment_failed
data: {"event":"reservation.payment_failed","scope":"showtime:01a22067-b9dd-7376-b78e-4f99bfe312c9","meta":{"event_id":"01a22068-c846-72de-a012-2d1291d4e6a5","type":"reservation.payment_failed","occurred_at":"2026-11-28T04:27:47.654Z","version":4},"data":{"reservation_id":"01a22068-4b13-71b2-9f0b-d6695af321f7","payment_ref":"gw-late-1","refund":{"amount":150000,"reason":"reservation was not active when payment arrived"}}}

```

The refund `reason` tells which actor ended the hold:

- `"hold expired before payment completed"`: the payment-service found the reservation still `paying` past its deadline and expired it itself (design §5.8 step 6). The `seats.released` and `reservation.payment_failed` events come from that call.
- `"reservation was not active when payment arrived"`: a reaper had already expired the reservation (`reservation.expired` arrived first), and the payment-service only recorded the refund (§5.8 step 4, D-021).

Both are 409 `PAYMENT_TOO_LATE`, and both record a `refunded` row in Postgres `payments`. A retry with the same `payment_ref` returns the stored body.

## 6. Other failure paths

Missing identity, invalid seats, unknown showtime, and completing a payment that was never started:

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -d '{"seats":[{"row":1,"col":1}]}' 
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
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":9,"col":9}]}' 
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

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":1,"col":6}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a22068-ce7d-754d-abb8-a23cee9f1e63",
  "status": "pending",
  "seats": [
    {
      "row": 1,
      "col": 6
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T04:28:09.245Z"
}
```

```sh
curl -X POST $BASE/api/payments/reservations/01a22068-ce7d-754d-abb8-a23cee9f1e63/complete -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-early-1"}' 
```
```
HTTP 409
{
  "code": "PAYMENT_NOT_STARTED",
  "message": "payment was not started for this reservation",
  "details": {
    "reservation_id": "01a22068-ce7d-754d-abb8-a23cee9f1e63",
    "status": "held"
  }
}
```

```sh
curl -X DELETE $BASE/api/tickets/reservations/01a22068-ce7d-754d-abb8-a23cee9f1e63 -H 'X-User-Id: alice' 
```
```
HTTP 200
{
  "reservation_id": "01a22068-ce7d-754d-abb8-a23cee9f1e63",
  "status": "cancelled"
}
```

## 7. SSE reconnect

Alice's SSE connection drops. While she is disconnected, Bob reserves a seat. Alice reconnects. **The missed `seats.held` is not replayed.** Alice must re-fetch the seat map (and her reservation, if she has one) to catch up.

```sh
curl -X POST $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/reservations -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":1,"col":2}]}' 
```
```
HTTP 202
{
  "reservation_id": "01a22068-d48d-7166-8a77-c04f88f27b31",
  "status": "pending",
  "seats": [
    {
      "row": 1,
      "col": 2
    }
  ],
  "amount": 150000,
  "expires_at": "2026-11-28T04:28:10.797Z"
}
```

After reconnecting, Alice re-fetches the seat map. Seat (1, 2) is `held`, although she never received an event for it:

```sh
curl $BASE/api/tickets/showtimes/01a22067-b9dd-7376-b78e-4f99bfe312c9/seats 
```
```
HTTP 200
{
  "showtime_id": "01a22067-b9dd-7376-b78e-4f99bfe312c9",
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
