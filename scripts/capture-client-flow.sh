#!/bin/sh
set -eu
root="$(cd "$(dirname "$0")/.." && pwd)"
BASE="${BASE_URL:-http://localhost:8080}"
OUT="${OUT:-$root/docs/client-flow.md}"
work="$(mktemp -d)"
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "$work"' EXIT
RUN="$(date -u +%H%M%S)"
ALICE_TOKEN="$("$root/scripts/mint-dev-token.sh" alice)"
BOB_TOKEN="$("$root/scripts/mint-dev-token.sh" bob)"
step=0

say() {
  printf '%s\n' "$*" >> "$OUT"
}

quote() {
  for arg in "$@"; do
    case "$arg" in
      *[!A-Za-z0-9_./:=@-]*) printf "'%s' " "$arg" ;;
      *) printf '%s ' "$arg" ;;
    esac
  done
}

call() {
  step=$((step + 1))
  body="$work/body-$step"
  code=$(curl -s -o "$body" -w '%{http_code}' "$@")
  shown=$(quote "$@" | sed "s|$BASE|\$BASE|g")
  say '```sh'
  say "curl $shown"
  say '```'
  say '```'
  say "HTTP $code"
  if [ -s "$body" ]; then
    jq . "$body" >> "$OUT" 2>/dev/null || cat "$body" >> "$OUT"
  fi
  say '```'
  say ''
  cp "$body" "$work/last"
}

field() {
  jq -r "$1" "$work/last"
}

listen() {
  curl -N -s -b "access_token=$2" "$BASE/sse" > "$work/sse-$1" &
  echo $! > "$work/pid-$1"
  sleep 1
}

unlisten() {
  sleep "${2:-1.5}"
  kill "$(cat "$work/pid-$1")" 2>/dev/null || true
  wait "$(cat "$work/pid-$1")" 2>/dev/null || true
}

show_sse() {
  say "SSE frames received by **$1** (\`curl -N -b \"access_token=\$${2}\" \$BASE/sse\`), in arrival order:"
  say ''
  say '```'
  if grep -qE '^(event|retry):' "$work/sse-$1"; then
    grep -E '^(retry|event|data|id):' "$work/sse-$1" | sed -E '/^(data|retry):/G' >> "$OUT"
  else
    say "(no events)"
  fi
  say '```'
  say ''
}

seconds_until() {
  target=$(date -d "$1" +%s)
  now=$(date +%s)
  echo $((target - now))
}

create_showtime() {
  opens=$(date -u -d "-1 second" +%Y-%m-%dT%H:%M:%SZ)
  call -X POST "$BASE/api/admin/showtimes" -H 'Content-Type: application/json' -d "{\"title\":\"$1\",\"hall\":\"Hall 1\",\"rows\":4,\"cols\":6,\"price\":150000,\"sale_opens_at\":\"$opens\"}"
  SHOW=$(field .id)
  i=0
  until [ "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/tickets/showtimes/$SHOW/seats")" = 200 ]; do
    i=$((i + 1))
    [ $i -lt 100 ] || { echo "showtime did not open" >&2; exit 1; }
    sleep 0.2
  done
}

hold=$(docker exec cinema-ticket-service-1 printenv HOLD_SECONDS)
extension=$(docker exec cinema-payment-service-1 printenv PAYMENT_EXTENSION_SECONDS)

: > "$OUT"
cat >> "$OUT" <<EOF
# Client flow: a full purchase with curl and an SSE listener

There is no frontend. This walkthrough is the reference for client developers. **Every request, response and SSE frame below was captured from the running stack** by \`scripts/capture-client-flow.sh\` on $(date -u +%Y-%m-%dT%H:%M:%SZ). Nothing was written by hand except the prose. Ids and timestamps are real.

The stack ran with \`HOLD_SECONDS=$hold\` and \`PAYMENT_EXTENSION_SECONDS=$extension\` so the expiry paths finish in seconds:

\`\`\`sh
./scripts/gen-dev-keys.sh
HOLD_SECONDS=$hold PAYMENT_EXTENSION_SECONDS=$extension docker compose up -d --build --wait
export BASE=http://localhost:8080
export ALICE_TOKEN=\$(./scripts/mint-dev-token.sh alice)
export BOB_TOKEN=\$(./scripts/mint-dev-token.sh bob)
./scripts/capture-client-flow.sh
\`\`\`

## Rules every client must follow

1. **Identity.** Send \`X-User-Id\` on every user route. The SSE connection authenticates with the cookie \`access_token\`, an EdDSA JWT whose \`sub\` equals that same user id (see \`docs/auth.md\`). User-targeted events are routed by \`sub\`.
2. **Open the SSE connection first**, then fetch the seat map, then apply \`seats.*\` events to it. Broadcast events are global: filter by \`data.showtime_id\` (the gateway has no topics, R-08).
3. **SSE delivery is at most once.** Redis pub/sub drops anything published while you are disconnected, and the gateway does not replay. **After every (re)connect, re-fetch the seat map and your reservation.** Section 8 shows a missed event.
4. **Use \`meta.version\`** to drop stale events: ignore a \`reservation.*\` event whose version is lower than the reservation version you already have. In rare races the same event can arrive twice, with different \`event_id\`s but the same \`event\` and \`meta.version\` (R-31): treat a repeat of that pair as a duplicate.
5. **The seat map is a view.** It can be a few milliseconds stale. Only \`POST /reservations\` decides; a 409 \`SEATS_UNAVAILABLE\` is the authoritative answer.
6. **202 pending** means the seats are locked to you. \`reservation.confirmed\` means the hold is also on its way to Postgres. You may pay as soon as you have the 202. Waiting for \`reservation.confirmed\`, or polling \`GET /reservations/{id}\`, is recommended. \`POST /start\` is optional: it only extends the deadline once (section 6 shows a payment without it).
7. **Every \`payment_ref\` is recorded exactly once.** A repeated ref replays its stored answer. A new ref for a reservation that has ended, or that is already paid, is recorded as a refund and gets its own \`reservation.payment_failed\`.
8. Timestamps are ISO-8601 UTC. Money is an integer in the smallest currency unit.

EOF

say '## 1. Happy path: reserve, pay, sold'
say ''
say 'An admin creates a showtime whose sale is already open. The loader opens it within about a second.'
say ''
create_showtime "Happy path"
listen alice "$ALICE_TOKEN"
listen bob "$BOB_TOKEN"
say 'Alice and Bob each open an SSE connection (shown at the end of the section). Alice loads the seat map:'
say ''
call "$BASE/api/tickets/showtimes/$SHOW/seats"
say 'Alice reserves two seats. The response is **202 pending**: the seats are hers in the space.'
say ''
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":2,"col":3},{"row":2,"col":4}]}'
RID=$(field .reservation_id)
sleep 0.5
say 'Alice polls her reservation (the alternative to waiting for `reservation.confirmed`):'
say ''
call "$BASE/api/tickets/reservations/$RID" -H 'X-User-Id: alice'
say 'Alice starts the payment. The deadline is extended once, by `PAYMENT_EXTENSION_SECONDS`. Repeating the call returns the same deadline.'
say ''
call -X POST "$BASE/api/payments/reservations/$RID/start" -H 'X-User-Id: alice'
call -X POST "$BASE/api/payments/reservations/$RID/start" -H 'X-User-Id: alice'
say 'The gateway reports the money as taken, and the client completes the payment. Repeating it with the same `payment_ref` is idempotent.'
say ''
call -X POST "$BASE/api/payments/reservations/$RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1-'"$RUN"'"}'
call -X POST "$BASE/api/payments/reservations/$RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-happy-1-'"$RUN"'"}'
call "$BASE/api/tickets/reservations/$RID" -H 'X-User-Id: alice'
unlisten alice
unlisten bob 0
show_sse alice ALICE_TOKEN
show_sse bob BOB_TOKEN
say 'Bob receives only the broadcast `seats.*` events. The `reservation.*` events reach Alice alone.'
say ''
HAPPY_SHOW=$SHOW

say '## 2. Seat conflict'
say ''
say 'Bob tries to buy a seat Alice already bought, then two seats where one is free and one is sold. The whole request fails, `details.seat` names the first seat that failed, and nothing is held.'
say ''
SHOW=$HAPPY_SHOW
listen bob "$BOB_TOKEN"
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":3}]}'
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":2,"col":5},{"row":2,"col":4}]}'
say 'A double click: Bob sends the same request twice. The second request loses, because the seats are already held by the first.'
say ''
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}'
BOB_RID=$(field .reservation_id)
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":4,"col":1}]}'
unlisten bob
show_sse bob BOB_TOKEN
say 'Only the successful reservation produced events. Failed reservations publish nothing.'
say ''

say '## 3. Cancel'
say ''
listen bob "$BOB_TOKEN"
say 'Bob cancels the hold from the double click. Cancel is allowed only while the reservation is `held`, and only by its owner. Another user gets 404.'
say ''
call -X DELETE "$BASE/api/tickets/reservations/$BOB_RID" -H 'X-User-Id: alice'
call -X DELETE "$BASE/api/tickets/reservations/$BOB_RID" -H 'X-User-Id: bob'
call -X DELETE "$BASE/api/tickets/reservations/$BOB_RID" -H 'X-User-Id: bob'
unlisten bob
show_sse bob BOB_TOKEN

say '## 4. Hold expiry'
say ''
say "Alice reserves and does nothing. After \`HOLD_SECONDS\` ($hold s) a reaper expires the hold and releases the seats."
say ''
listen alice "$ALICE_TOKEN"
listen bob "$BOB_TOKEN"
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":1},{"row":3,"col":2}]}'
RID=$(field .reservation_id)
wait_s=$(( $(seconds_until "$(field .expires_at)") + 3 ))
sleep "$wait_s"
say "About ${wait_s} s later:"
say ''
call "$BASE/api/tickets/reservations/$RID" -H 'X-User-Id: alice'
call -X POST "$BASE/api/payments/reservations/$RID/start" -H 'X-User-Id: alice'
unlisten alice
unlisten bob 0
show_sse alice ALICE_TOKEN
show_sse bob BOB_TOKEN

say '## 5. Late payment with refund'
say ''
say "Alice reserves and starts the payment, but the gateway answers after the extended deadline (hold + $extension s). The money is recorded for refund, the seats are released, and the response is 409 \`PAYMENT_TOO_LATE\` with a refund block."
say ''
listen alice "$ALICE_TOKEN"
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":3,"col":5}]}'
RID=$(field .reservation_id)
LATE_RID=$RID
call -X POST "$BASE/api/payments/reservations/$RID/start" -H 'X-User-Id: alice'
wait_s=$(( $(seconds_until "$(field .expires_at)") + 2 ))
sleep "$wait_s"
say "About ${wait_s} s later, after the deadline:"
say ''
call -X POST "$BASE/api/payments/reservations/$RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1-'"$RUN"'"}'
call -X POST "$BASE/api/payments/reservations/$RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-1-'"$RUN"'"}'
call "$BASE/api/tickets/reservations/$RID" -H 'X-User-Id: alice'
unlisten alice
show_sse alice ALICE_TOKEN
cat >> "$OUT" <<'EOF'
The refund `reason` tells which actor ended the hold:

- `"hold expired before payment completed"`: the payment-service found the reservation still `paying` past its deadline and expired it itself (design §5.8 step 4). The `seats.released` and `reservation.payment_failed` events come from that call.
- `"reservation was not active when payment arrived"`: a reaper had already expired the reservation (`reservation.expired` arrived first), and the payment-service only recorded the refund (§5.8 step 5, D-021).

Both are 409 `PAYMENT_TOO_LATE`, and both record a `refunded` row in Postgres `payments`. A retry with the same `payment_ref` returns the stored body.

EOF

say '## 6. Paying without start, a second payment after a refund, a second payment after a sale'
say ''
say 'Payment does not require `/start`. Alice reserves and completes directly:'
say ''
listen alice "$ALICE_TOKEN"
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":1,"col":6}]}'
RID=$(field .reservation_id)
call -X POST "$BASE/api/payments/reservations/$RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-direct-'"$RUN"'"}'
say 'The gateway charges Alice a second time with a different reference. The second payment is recorded and refunded; the sale stands:'
say ''
call -X POST "$BASE/api/payments/reservations/$RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-double-'"$RUN"'"}'
call "$BASE/api/tickets/reservations/$RID" -H 'X-User-Id: alice'
say 'A further payment for the reservation from section 5, which already ended with a refund, gets its own refund record:'
say ''
call -X POST "$BASE/api/payments/reservations/$LATE_RID/complete" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"payment_ref":"gw-late-2-'"$RUN"'"}'
call "$BASE/api/tickets/reservations/$LATE_RID" -H 'X-User-Id: alice'
unlisten alice
show_sse alice ALICE_TOKEN

say '## 7. Other failure paths'
say ''
say 'Missing identity, invalid seats and an unknown showtime:'
say ''
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -d '{"seats":[{"row":1,"col":1}]}'
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: alice' -d '{"seats":[{"row":9,"col":9}]}'
call "$BASE/api/tickets/showtimes/00000000-0000-0000-0000-000000000000/seats"

say '## 8. SSE reconnect'
say ''
say "Alice's SSE connection drops. While she is disconnected, Bob reserves a seat. Alice reconnects. **The missed \`seats.held\` is not replayed.** Alice must re-fetch the seat map (and her reservation, if she has one) to catch up."
say ''
listen alice "$ALICE_TOKEN"
unlisten alice 0.5
call -X POST "$BASE/api/tickets/showtimes/$SHOW/reservations" -H 'Content-Type: application/json' -H 'X-User-Id: bob' -d '{"seats":[{"row":1,"col":2}]}'
listen alice "$ALICE_TOKEN"
say 'After reconnecting, Alice re-fetches the seat map. Seat (1, 2) is `held`, although she never received an event for it:'
say ''
call "$BASE/api/tickets/showtimes/$SHOW/seats"
unlisten alice
show_sse alice ALICE_TOKEN
say 'The reconnected stream starts empty apart from the `retry:` hint: the event published while Alice was offline is gone.'
say ''
say 'Client reconnect checklist:'
say ''
say '1. Reconnect to `/sse`. The gateway sends `retry: 3000`, so browsers reconnect after 3 s.'
say '2. `GET /api/tickets/showtimes/{id}/seats` and replace the whole map.'
say '3. `GET /api/tickets/reservations/{id}` for your active reservation and replace its state and `expires_at`.'
say '4. Resume applying events, dropping any whose `meta.version` is lower than what you have.'
echo "wrote $OUT"
