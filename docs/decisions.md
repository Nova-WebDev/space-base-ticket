# Decisions

Autonomous decisions taken while the owner was away. Each one keeps the no-double-booking invariants (design §6) and the hot-path rules (CLAUDE.md rules 2 to 4) intact. Entries marked **NEEDS-REVIEW** await the owner. **APPROVED** marks a decision the owner explicitly approved, and **SUPERSEDED** marks one an owner decision replaced. The status summary is at the end of this file.

Owner-approved decisions (C1, C2, SSE identity, JWT audience `cinema`, port 8080, `/sse` → `/events`) are recorded in `docs/design.md` and `docs/hazelcast-client-notes.md`, not here.

---

## D-001 Member health check through the REST `HEALTH_CHECK` group — NEEDS-REVIEW

- **Context:** compose health checks need a member readiness signal. The REST API is off by default in 5.7.
- **Options:** (a) enable REST with only the `HEALTH_CHECK` endpoint group; (b) a TCP probe on 5701; (c) a client-based probe script.
- **Choice:** (a). `CLUSTER_READ`, `CLUSTER_WRITE`, `DATA`, `HOT_RESTART`, `WAN` and `CP` groups are explicitly disabled.
- **Why:** `/hazelcast/health/ready` reports real node readiness, while a TCP probe only proves the port is open. Data endpoints stay closed.

## D-002 nginx upstreams use shared `zone`s — NEEDS-REVIEW

- **Context:** with `worker_processes auto`, every nginx worker kept its own round-robin position, and 6 sequential requests all hit one ticket-service replica (measured).
- **Choice:** `zone <name> 64k;` in each upstream, so all workers share one round-robin state. Verified: 6 requests went to 3 distinct replicas in rotation, and e2e `test_ticket_requests_round_robin_across_three_replicas` checks it.
- **Why:** design §9 and phases.md require round robin across the replicas.

## D-003 Test-environment timings — NEEDS-REVIEW

- **Context:** phases.md fixes `HOLD_SECONDS=3` and `PAYMENT_EXTENSION_SECONDS=3` for tests and says nothing about the other intervals.
- **Choice:** in `docker-compose.test.yml`: `REAPER_INTERVAL_MS=500`, `SETTLE_GRACE_MS=2000`, `LOADER_INTERVAL_MS=300`. Production defaults (§12) are unchanged in `docker-compose.yml`.
- **Why:** with a 3 s hold, a 1 s reaper interval with 20 % jitter would make expiry tests wait up to 4.2 s per hold. Shorter intervals keep the suite fast without changing any assertion. The deadlines themselves are unchanged.

## D-004 Test compose layout: `infra` aggregate and `<service>-integration` runners — NEEDS-REVIEW

- **Context:** CLAUDE.md commands use `up -d --build infra` and `<service>-unit` runners. Integration tests live in each service's `tests/integration`.
- **Choice:** `infra` is a no-op container that depends on a healthy nginx, which transitively depends on the whole healthy stack. Runners `<service>-unit`, `<service>-integration` and `e2e` are in profile `tests`, so `up` never starts them. Postgres runs on tmpfs with `fsync=off` (data is disposable).
- **Why:** it matches the documented commands exactly and keeps the runners out of normal `up`.

## D-005 e2e runner mounts the Docker socket — NEEDS-REVIEW

- **Context:** e2e test 10 (worker restart) and test 11 (member loss) must stop and start containers of the test project.
- **Choice:** the e2e container mounts `/var/run/docker.sock` and `scripts/`. `scripts/chaos-kill-member.sh` uses the `docker` CLI when present and otherwise the Docker Engine API over the socket with `curl`.
- **Why:** the alternative, running chaos steps from the host around the test run, would split one test across two processes. The socket is mounted only into the test-profile runner, never into a service.

## D-006 `X-Service` and `X-Instance` response headers — NEEDS-REVIEW

- **Choice:** every Python service adds `X-Service` (service name) and `X-Instance` (container hostname) to each response.
- **Why:** tests prove round robin and the cross-replica near-cache staleness requirement (design §14) through nginx. This leaks container hostnames to clients; strip them at nginx in production (`proxy_hide_header`).

## D-007 Shell token minter for the curl walkthrough — NEEDS-REVIEW

- **Choice:** `scripts/mint-dev-token.sh <user> [ttl]` mints an EdDSA JWT with `openssl` only. Python tests use `e2e/support/tokens.py`.
- **Why:** `docs/client-flow.md` must work with curl only.

## D-008 Ringbuffer wildcard config `persistence-events-*` — NEEDS-REVIEW

- **Context:** integration tests for the persistence path run while the real worker consumes `persistence-events`. Sharing that ringbuffer would let two consumers race on one offset.
- **Choice:** `hazelcast.yaml` adds `persistence-events-*` with the same settings (capacity 200000, backup 1, TTL 3600 s). The ringbuffer name is configurable (`PERSISTENCE_RINGBUFFER`, default `persistence-events`), and integration tests use a unique `persistence-events-it-<uuid>`.
- **Why:** tests exercise the real configuration without disturbing the running worker.

## D-009 Loader claims the Postgres row before writing Hazelcast — NEEDS-REVIEW

- **Context:** design §5.1 step 3.2 orders `put(showtimes[id], loading)` first, then the Postgres status `loading`. If `PATCH` reschedules the sale between those two steps, Hazelcast holds a `loading` entry for a sale that Postgres now says opens later.
- **Options:** (a) the design order; (b) first a conditional Postgres claim, `UPDATE … SET status='loading' WHERE id=? AND status IN ('scheduled','loading') AND sale_opens_at <= now()`, and only on success write Hazelcast.
- **Choice:** (b). The remaining steps (put loading, `put_all` seats in chunks of 1000, `get`, then `replace_if_same(loading → open)` with the value just read, then Postgres `open`) are as designed.
- **Why:** `PATCH` and the claim serialize on the same row, so a reschedule either wins (the claim fails, and nothing is written to Hazelcast) or loses (`PATCH` returns 409). Crash safety is unchanged: every step is re-run safely. Unit tests crash at each of the 5 steps and re-run; integration tests cover a partial seat fill and an open-in-Hazelcast-only showtime.

## D-010 One loader pass at a time, guarded by a Postgres advisory lock — NEEDS-REVIEW

- **Context:** design §5.1 assumes one worker. If two loaders ran at once (a second worker replica, or an overlapping restart), a slow loader could run `put_all("A")` after the other had opened the sale and reservations had started, overwriting holds. That would break I1.
- **Choice:** each loader pass runs only while it holds session-level `pg_try_advisory_lock(7311001)`. Without the lock the pass does nothing. The lock is released when the connection closes, so a crashed worker does not block the next one.
- **Why:** this makes the "single loader" assumption enforced rather than assumed, at the cost of one extra Postgres round trip per pass (off the hot path). Integration test `test_second_loader_is_excluded_by_the_advisory_lock`.

## D-011 Validation failures map to the route's domain error code — NEEDS-REVIEW

- **Context:** FastAPI returns 422 for body or type errors. Design §9 lists `400 INVALID_SHOWTIME` (admin) and `400 INVALID_SEATS` (tickets).
- **Choice:** each router uses a route class that converts `RequestValidationError` into the domain error of that router: admin → `INVALID_SHOWTIME`, tickets → `INVALID_SEATS`, payments → `INVALID_PAYMENT_REQUEST` (a new code; design §9 lists none for a bad `/complete` body). Unknown fields are rejected. Integers must be JSON integers. A fallback handler returns `400 INVALID_REQUEST`, and unknown routes return `404 NOT_FOUND` with the standard error body.
- **Why:** it keeps one error shape and the codes the design names.

## D-012 Per-test Postgres database for worker integration tests — NEEDS-REVIEW

- **Choice:** every worker integration test creates a fresh database `cinema_it_<random>` (as the `postgres` superuser), runs the real `alembic upgrade head` against it, and drops it afterwards.
- **Why:** the real worker of the test stack polls `cinema` and would otherwise load the test's showtimes itself, hiding whether the in-process loader works. Advisory locks are per database, so the two never interfere. It also tests the migrations on every run.

## D-013 Ids are UUIDv7 — NEEDS-REVIEW

- **Choice:** `IdGenerator` uses `uuid.uuid7()` (Python 3.14).
- **Why:** time-ordered ids keep Postgres primary-key inserts local in the index. Any UUID satisfies the design.

## D-014 CAS token is the value read or the value this actor just wrote — NEEDS-REVIEW

- **Context:** CLAUDE.md rule 5 requires passing "the value returned by `get`" as the CAS expected value. After a successful `replace_if_same(old, new)`, the settle step would need one more `get` to obey that literally.
- **Choice:** a `StoredReservation` carries an opaque token. It is either the exact `HazelcastJsonValue` returned by `get` or `entry_set`, or the exact `HazelcastJsonValue` object this actor just wrote with a successful CAS. Nothing is ever re-serialized to build an expected value.
- **Why:** the stored bytes equal the written bytes, so this is the same comparison and saves one round trip per settle. A concurrent writer still makes the CAS fail as it should. Covered by `test_reservation_cas_uses_the_exact_stored_value` (real cluster).

## D-015 Reserve re-checks its own deadline after acquiring all seats — NEEDS-REVIEW

- **Context:** if acquisition took longer than `HOLD_SECONDS`, a reaper could expire the reservation and release its seats while the reserve loop was still acquiring later seats. Those later seats would stay held by an expired, settled reservation forever: an availability leak, not a double booking.
- **Choice:** after the last acquire, `if now >= expires_at`, roll back and return `409 SEATS_UNAVAILABLE` with `details.reason = "hold_expired_during_reserve"`. If the check passes, every acquire happened before `expires_at`, so no expiry (which requires `now >= expires_at` on the same host clock) can have run yet.
- **Why:** it closes the leak for free. Unit test `test_hold_expiring_during_acquisition_is_rolled_back`.

## D-016 Every actor that observes a due hold expires it (I5), including reads and cancel — NEEDS-REVIEW

- **Context:** design §5.4 describes `GET /reservations/{id}` as a plain read, and §5.5 says cancel is allowed only from `held`. Invariant I5 says any actor that observes `now >= expires_at` performs the expire transition.
- **Choice:** `GetReservation` and `CancelReservation` run the expire transition (CAS, release, settle, events) when they find an active reservation past its deadline. GET then returns `status: "expired"`, and cancel returns `409 RESERVATION_NOT_CANCELLABLE` with `status: "expired"`.
- **Why:** a client polling GET never sees `held` after its deadline, even if every reaper is down. One CAS winner still exists, so events are not duplicated.

## D-017 Not-yet-loaded showtime returns 404, not 409 (e2e test 8) — NEEDS-REVIEW

- **Context:** design §14 test 8 says "reserving before `sale_opens_at` gives 409 `SALE_NOT_OPEN`". But design §5.1, §5.2 and §5.3 and the Phase 1 test require that Hazelcast holds **no** entry before the sale opens, and that a missing showtime is `404 SHOWTIME_NOT_FOUND`. The ticket-service cannot tell "scheduled" from "unknown" without Postgres, which rule 3 forbids on the request path.
- **Options:** (a) return 409 for every unknown showtime, which hides genuine 404s; (b) let the worker write a `scheduled` entry to Hazelcast at creation, which changes the data contract and contradicts the Phase 1 test; (c) keep 404 before loading and 409 `SALE_NOT_OPEN` only while the entry is `loading`.
- **Choice:** (c). E2e test 8 asserts 404 `SHOWTIME_NOT_FOUND` before `sale_opens_at`, 409 `SALE_NOT_OPEN` while the entry is `loading`, and 202 once the loader has opened it.
- **Why:** it is the only option that keeps both the data contract and rule 3.

## D-018 Repair re-persists and publishes seat events for the seats it changed — NEEDS-REVIEW

- **Context:** design §5.6 step 2 re-applies seat effects and settles. A crash between the state CAS and the background tasks also loses the persistence event and the SSE events.
- **Choice:** after a successful repair, the reaper re-adds a persistence event for the entry (type from its status; duplicates are safe because of version-guarded upserts, §5.9) and publishes `seats.sold` or `seats.released` listing only the seats whose CAS it won. It does not re-send user-targeted `reservation.*` events.
- **Why:** Postgres would otherwise never learn about a transition whose actor crashed. Seat events follow the "only the CAS winner publishes" rule, so they are never duplicated.

## D-019 `reservations-it-*` map config for isolated integration tests — NEEDS-REVIEW

- **Context:** the test stack's three ticket-service replicas run reapers on `reservations`. They expired or repaired probe entries while a predicate test ran (observed once: the "due" probe was expired between create and query).
- **Choice:** `hazelcast.yaml` adds `reservations-it-*` with the same backup, eviction and index settings. The predicate adapter test uses a unique `reservations-it-<uuid>`. Tests that verify reaper *outcomes* (crash recovery) stay on `reservations` and assert only the outcome, which either reaper may produce.

## D-020 `complete` on a `held` reservation: 409 PAYMENT_NOT_STARTED, and expire it if it is due — SUPERSEDED by owner decision R-18 (Phase 6)

- **Context:** design §5.8 step 2 says `held` gives 409 `PAYMENT_NOT_STARTED`. I5 also applies when the hold is past its deadline.
- **Choice:** `held` and not due: 409 `PAYMENT_NOT_STARTED` with `details.status = "held"`, and nothing is recorded. `held` and due: run the expire transition first (CAS, release, settle, events), then 409 `PAYMENT_NOT_STARTED` with `details.status = "expired"`. A retry then hits the "expired without payment" branch and records a refund (409 `PAYMENT_TOO_LATE`).
- **Why:** it follows §5.8 literally and still honours I5. **Open question for the owner:** should a payment that arrives without `/start` also be refunded on the first call? Today the first call returns 409 without recording the money.

## D-021 `payment_failed` is also sent when money arrives for an already ended reservation — NEEDS-REVIEW

- **Context:** design §4 lists `reservation.payment_failed` only for the late-complete transition (`paying → expired`). §5.8 step 4 records a refund for a plain `expired` or `cancelled` reservation but lists no event.
- **Choice:** publish `reservation.payment_failed` with the refund block in both cases, and persist the refund (persistence type follows the status: `reservation.expired` or `reservation.cancelled`, with a new version that carries `payment`).
- **Why:** the user must learn that the money will be refunded, whichever path recorded it. Postgres needs the `payments` row (`refunded`) either way.

## D-022 Recording a refund on an ended reservation keeps its `settled` flag — NEEDS-REVIEW

- **Choice:** `with_payment` bumps `version` and `updated_at` and sets `payment`. It does **not** reset `settled`, unlike state transitions.
- **Why:** the seat effect of that terminal state already ran. Resetting `settled` would only make the repair sweep redo idempotent seat CASes. Unit test `test_payment_for_ended_reservation_records_a_refund`.

## D-023 `start` on a `paying` reservation past its deadline expires it — NEEDS-REVIEW

- **Context:** design §5.7 step 2 says `paying` returns 200 with the current entry.
- **Choice:** `paying` and not due returns 200 with the current entry, with no extension. `paying` and due: the expire transition (I5), then 409 `RESERVATION_EXPIRED`.
- **Why:** a 200 with a deadline in the past would invite a doomed payment. Unit test `test_start_on_paying_past_deadline_expires_it`.

## D-024 nginx re-resolves upstreams every 2 s — NEEDS-REVIEW

- **Context:** nginx resolved service names once at start. After `docker compose up --build` recreated the ticket-service replicas with new IPs, every e2e request through nginx failed while nginx stayed "healthy" (observed: 12 of 18 e2e tests failed).
- **Choice:** `resolver 127.0.0.11 valid=2s` and `server <svc>:8000 resolve` in each upstream (nginx 1.31.8 supports `resolve` with `zone`). Verified: after force-recreating all replicas without touching nginx, the infrastructure suite passed and round robin still reached 3 instances.
- **Why:** replicas can be recreated or scaled without restarting nginx.

## D-025 Consumer applies each event inside a savepoint; deterministic integrity errors become violations — NEEDS-REVIEW

- **Context:** design §5.9 says to retry a failed batch without advancing. An event that can never apply (for example, a reservation whose showtime is not in Postgres, which breaks the foreign key) would then block the consumer forever.
- **Choice:** one transaction per batch, as designed, with a `SAVEPOINT` per event. An `IntegrityError` from one event rolls back only that event and records `invariant_violations(kind = "unapplicable_event")` with the error. Any other failure (connection loss, timeout) rolls back the whole batch, which is retried with the backoff 1, 2, 4, 8, 16, then 30 s without advancing.
- **Why:** the alarm table still fires (the e2e suite asserts it stays empty), and the consumer cannot be wedged by one bad event. Integration test `test_event_for_an_unknown_showtime_is_recorded_not_retried_forever`.

## D-026 Malformed ringbuffer items and payment conflicts are recorded violations — NEEDS-REVIEW

- **Choice:** an item that is not valid `PersistenceEvent` JSON is recorded as `malformed_event` (sequence plus the first 2000 characters) and skipped. A `payments` row that already exists with a different `(payment_ref, result)` is recorded as `payment_conflict`. Duplicates with equal values are ignored. `sold_seats` conflicts for a different reservation are `double_sale`, logged at CRITICAL (design §5.9 step 6). Double sales are detected with `INSERT … ON CONFLICT DO NOTHING RETURNING` plus a lookup, so the batch transaction is never aborted by the unique key.
- **Why:** each of these is a broken invariant, and none of them should stop the consumer.

## D-027 Gaps are detected from the first sequence actually returned — NEEDS-REVIEW

- **Context:** design §5.9 step 3 compares the head sequence with `last_sequence + 1`. `read_many` clamps a stale start sequence to the head (verified in Phase 0), so the first returned sequence carries the same information without an extra `head_sequence` round trip.
- **Choice:** `gap = first_returned − (last_sequence + 1)` when positive, logged at ERROR, and consumption continues from there. When it is **negative** (the ringbuffer restarted at 0 after a full cluster loss), the consumer logs CRITICAL and resets the stored offset to the new sequence. Otherwise the forward-only offset update would keep Postgres pointing past every new event.
- **Why:** both cases are logged loudly and neither wedges the consumer. Unit tests `test_gap_is_logged_…` and `test_sequence_regression_…`, and integration test `test_offset_reset_after_sequence_regression_on_postgres`.

## D-028 Blocking `read_many` timeouts are treated as idle — NEEDS-REVIEW

- **Choice:** `read_many(last + 1, min = 1, max = PERSIST_BATCH_MAX)` blocks on an empty ringbuffer until the client invocation timeout (120 s default). `OperationTimeoutError` and `HazelcastTimeoutError` are treated as "no events" and the read is reissued immediately. Other read errors back off.
- **Why:** it avoids cancelling parked server-side reads, which would accumulate blocked operations on the member.

## D-029 Reserve rollback after an error also releases the seat that was in flight — NEEDS-REVIEW

- **Context (bug found while preparing chaos test 11):** if a seat `replace_if_same(A → reservation_id)` executes on a member but the response is lost (the member dies, or the connection drops), the client raises. Rollback used to release only the seats already confirmed as acquired, and then `remove_if_same` deleted the reservation. The in-flight seat stayed held by a reservation id that no longer existed. No reaper or repair could find it, so it was **lost forever**. This is an availability leak, not a double booking (I1 still held).
- **Choice:** `ReserveSeats` tracks the seat in flight. On an unexpected exception, the rollback releases `acquired + [in_flight]`. The release is a CAS that expects the reservation's own id, so it is harmless if the acquire never applied. A plain `False` from the acquire stays unambiguous, because the client does not redo non-idempotent operations (`redo_operation` is left at its default, `False`).
- **Why:** it closes the leak at the cost of at most one extra CAS, on the error path only. Unit test `test_lost_response_after_a_member_applied_the_cas_still_releases_that_seat`.
- **Phase 5 follow-up:** the rollback used to stop at the first release that raised. Now it tries every attempted seat independently. It removes the reservation entry only if every release returned without error. Otherwise it keeps the `held` entry, so the reaper expires it and releases the rest. Releases are always `replace_if_same(seat_key, reservation_id, "A")`; `SeatRepository` has no plain put. Unit tests `test_rollback_tries_every_seat_and_keeps_the_entry_when_a_release_errors` and `test_seat_conflict_rollback_with_a_failing_release_still_returns_conflict`. The "plain `False` is unambiguous" assumption above turned out to be wrong under member loss; see D-032.

## D-030 Faster failure detection and 503 for space errors — NEEDS-REVIEW

- **Context:** in the first run of chaos test 11, after `SIGKILL` of hz2, at least one request through nginx hung for more than 30 s (`httpx.ReadTimeout`). Members and clients use 60 s heartbeat timeouts by default, so operations on the dead member's partitions stall until it is declared dead.
- **Choice (implemented, not yet verified):**
  - members: `hazelcast.heartbeat.interval.seconds: 1` and `hazelcast.max.no.heartbeat.seconds: 10`;
  - all three Python clients: `heartbeat_timeout = HZ_HEARTBEAT_TIMEOUT_SECONDS` (10);
  - ticket-service and payment-service map any `HazelcastError` to `503 SPACE_UNAVAILABLE` (previously a generic `500 INTERNAL_ERROR`).
- **Why:** it bounds the failover stall to about 10 s, and clients get a retryable status. Risk: 10 s is more sensitive to long GC pauses (false member removal) than 60 s.
- **Verified (Phase 5):** chaos test 11 measured a slowest request of 10.13–10.72 s in 12 of 17 runs. In the other 5 it was 15.05–15.14 s; see D-033 for that tail. No request came near the 30 s client timeout. Members logged the removal of hz2 about 10.9 s after its last heartbeat.

## D-031 Integration tests use an isolated reservations map — NEEDS-REVIEW

- **Context (bug found by chaos test 11's autouse check):** the ticket-service and payment-service integration tests wrote probe reservations, for Hazelcast-only showtimes, into the shared `reservations` map. The test stack's own ticket-service reapers expired or repaired them and persisted them to the main ringbuffer. The worker then recorded `unapplicable_event` violations (foreign key: the showtime does not exist in Postgres). The e2e `invariant_violations` check correctly failed.
- **Choice:** the map name is configurable (`RESERVATIONS_MAP`, default `reservations`). The integration runners use `reservations-it-ticket` and `reservations-it-payment` (indexes from the `reservations-it-*` wildcard config, D-019), together with their own ringbuffers (D-008).
- **Status:** after a fresh `down -v` / `up`, `ticket-service-integration` gave 11 passed and `payment-service-integration` gave 4 passed. The chaos test run after that reported no violation failure. The remaining failure was the status-code assertion (see `docs/progress.md`).

## D-032 Reserve rollback also releases the seat whose acquire returned `False` — NEEDS-REVIEW (extended in Phase 6 by owner decision R-29: a `False` acquire is first checked for ownership)

- **Context (found by chaos test 11, 2 of 18 runs before the fix):** the first space snapshot after the burst showed seats held by a reservation id that was no longer in `reservations`. While hz2 was dying, hz1 logged member-side `ReplaceIfSameOperation` invocations on `seats` with `invokeCount=7` and `ResponseAlreadySentException`. A member re-invokes an operation when its target leaves. If the dead owner had already applied `A → reservation_id` and replicated it to the backup, the retry on the promoted backup sees `reservation_id`, not `"A"`, and returns `False`. The reserve then treated the seat as taken by someone else, released only the earlier seats and removed the entry. The seat was orphaned. This is the same availability leak as D-029, but through a `False` result instead of an exception. It is not a double booking (I1 holds).
- **Options:** (a) after a `False`, `get` the seat to check whether we own it (one extra read, still a CAS decision afterwards); (b) always include the failed seat in the rollback, releasing it with `replace_if_same(seat_key, reservation_id, "A")`; (c) keep the entry and let the reaper clean up after `HOLD_SECONDS`.
- **Choice:** (b). The release CAS expects this reservation's own id, so it is a no-op when another reservation really holds the seat (unit test `test_release_of_the_conflicting_seat_never_touches_another_reservations_hold`). When the `False` came back, the member-side invocation has finished, so no later application can follow the release.
- **Cost:** one extra CAS round trip on every `409 SEATS_UNAVAILABLE` response. Design §5.3 step 7.1 ("release every seat already acquired") becomes "every seat attempted", a strict superset.
- **Tests:** unit `test_acquire_retried_by_a_member_after_it_applied_reports_false_and_is_still_released`. Chaos test 11 then passed 11 consecutive runs (8, then the 3 final e2e runs) with no orphan. On the production stack, a 900-request burst with a member kill left all 900 seats `"A"` after expiry, although 39 acquires had reported a false `False`.
- **Other CASes with the same ambiguity:** a reservation-state CAS that is applied twice reports `False` to the actor that really won. That actor re-reads, sees its own result and returns the idempotent answer, but skips the seat effects. The entry stays `settled = false`, and the repair sweep (§5.6 step 2) applies the seat effects after `SETTLE_GRACE_MS`. A seat release or sell that reports `False` after applying is omitted from that actor's `seats.*` event, which affects the view only. Recorded as R-29.

## D-033 Client `operation_backup_timeout` is 2 s (default 5 s) — NEEDS-REVIEW

- **Context:** after D-030, 5 of 17 chaos runs still had a slowest request of 15.05–15.14 s, a constant 5 s above the others. Lowering the client `connection_timeout` from 5 s to 2 s left the tail unchanged (4 of 13 runs still 15.05–15.12 s), so that change was reverted. The Python client waits for backup acks itself (`backup_ack_to_client_enabled = True`), up to `operation_backup_timeout = 5.0` s, when a backup replica is on a member that has died but has not yet been removed.
- **Choice:** `HZ_OPERATION_BACKUP_TIMEOUT_SECONDS` (default 2) is passed as `operation_backup_timeout` in all three clients. `fail_on_indeterminate_operation_state` stays `False`, the default, so a write whose backup ack times out still returns the primary's result. That is the same semantics as before, with a shorter wait.
- **Measured:** in 11 consecutive chaos runs after the change (8, then the 3 final e2e runs), the slowest request was 9.44–10.93 s. Test 11 now asserts the slowest request is below member heartbeat timeout + backup timeout + 1 s = 13 s.
- **Risk:** none for correctness. The primary has already applied the write, and backups are re-created by migration.

## D-034 Internal `GET /stats/near-cache` on each ticket-service replica — NEEDS-REVIEW

- **Context:** design §2 and §15 require numbers showing that the seat map makes no network calls in steady state. The Python client has no public near-cache statistics API on the asyncio client, but `NearCache.get_statistics()` exists on the internal near-cache objects.
- **Choice:** `app/hazelcast.py` `near_cache_statistics(client)` reads `client._near_cache_manager.list_near_caches()` and returns the counters of each near cache. `GET /stats/near-cache` on port 8000 exposes them. nginx does not route it (only `/api/*`, `/sse` and `/health`), so it is reachable only on the compose network. `loadtest/bench.sh` reads it with `docker exec`. Integration test `test_near_cache_statistics_report_hits_and_misses_of_a_seat_map`.
- **Risk:** it depends on a private client attribute (`_near_cache_manager`). A client upgrade can break it; the integration test would catch that. It is read-only and never used for decisions.

## D-035 `docs/client-flow.md` is generated by `scripts/capture-client-flow.sh` — NEEDS-REVIEW

- **Context:** every request, response and SSE event in the walkthrough must come from the running stack.
- **Choice:** the script runs every step with curl (and `curl -N` listeners for alice and bob) against `BASE_URL` and writes the whole document, including the exact commands, status codes, bodies and SSE frames. The prose is fixed text in the script. To keep the expiry paths short, the capture uses a stack started with `HOLD_SECONDS=20 PAYMENT_EXTENSION_SECONDS=10`; the document states this. The script needs `curl`, `jq`, `openssl` and `docker` (to read the timings from the running containers).
- **Why:** re-running the script refreshes the document after any API change, so it cannot drift from the system.

---

## Phase 6 (owner decisions on `docs/REPORT.md`)

The owner approved six changes: R-30, R-18, R-17, R-29, R-13 and the Redis outage test. They are now in `docs/design.md` (§3.3, §3.4, §3.6, §4, §5.3, §5.8, §5.9, §5.10, §8, §9, §11, §12, §14). The entries below record only the points where I had to choose an interpretation.

## D-036 A new `payment_ref` on a `sold` reservation is refunded and answered `409 ALREADY_PAID` — NEEDS-REVIEW

- **Context:** the owner decision for R-17 says every incoming ref is recorded exactly once, as paid or refunded. Design §5.8 previously answered a different ref on `sold` with `409 ALREADY_PAID` and recorded nothing.
- **Choice:** append `{ref, refunded, "reservation was already paid with another payment"}` with a CAS, publish `reservation.payment_failed`, and return `409 ALREADY_PAID` with `details.payment_ref` and `details.refund`. A retry with that ref replays the same body.
- **Why:** it keeps the error code clients already know and satisfies "every ref recorded exactly once".

## D-037 `payment_ref` is unique per reservation in the space and globally only in Postgres — APPROVED (owner, Phase 7)

- **Context:** "payments are keyed by payment_ref (unique)". Enforcing global uniqueness in the space would need a new `payments` map with `put_if_absent`, which changes the data contract and adds a round trip to every payment.
- **Choice:** the space enforces exactly-once per reservation (the ref list grows only by CAS, and a known ref is replayed). Postgres `payments` has `payment_ref` as its primary key. The same ref arriving for a second reservation is recorded as an `invariant_violations` row of kind `payment_conflict`, and the first row is kept.
- **Why:** real gateway refs are unique. A reused ref across reservations is a client or gateway bug, and the alarm table catches it.
- **Found by this choice:** the e2e suite reused fixed refs across tests and runs (`pay-7`, `pay-late`), and the alarm fired. The tests now use a unique ref per call or per run (D-044).

## D-038 Entry field `payments` (a list with `recorded_at`) replaces `payment` — NEEDS-REVIEW

- **Choice:** the entry has `payments: [{ref, result, reason, recorded_at}]` instead of `payment`. `GET /api/tickets/reservations/{id}` returns `payments` with `recorded_at` as ISO UTC. Postgres `payments.created_at` is `recorded_at`.
- **Migration:** worker migration `0002` moves the `payments` primary key from `reservation_id` to `payment_ref` and indexes `reservation_id`. Entries already in a running cluster with the old `payment` field are **not** migrated. A rolling upgrade during a live sale is not supported; deploy between sales.

## D-039 `complete` on a due `held` reservation behaves like a late complete — NEEDS-REVIEW

- **Choice:** CAS `held → expired` with the refund appended. Events are `seats.released(expired)` and `reservation.payment_failed`, as for `paying → expired` with a refund. `reservation.expired` is not sent.
- **Why:** it is one transition with one meaning: the money came too late.

## D-040 The background-task cap drops new tasks and is shared by persistence and SSE — SUPERSEDED by D-047 (owner, Phase 7). The drop-new-work behaviour is kept

- **Options:** (a) drop the new task; (b) drop the oldest task; (c) reject the request with 503 (backpressure); (d) separate caps for persistence and SSE.
- **Choice:** (a), with one cap per process, `MAX_PENDING_BACKGROUND_TASKS` (default 10000). Every drop is logged at ERROR and counted (`GET /stats/tasks`, internal, port 8000, not routed by nginx).
- **Why:** (c) would make selling depend on persistence, which design §11 rules out ("Worker down: holds and payments keep working"). (b) cancels work that is already retrying for older transitions. (d) is simpler to reason about but was not asked for.
- **Measured consequence:** with a full ringbuffer, the stuck persistence tasks fill the cap, so SSE publishes for new transitions are dropped too, although Redis is healthy (integration `test_full_ringbuffer`: 151 of 200 reservations' tasks dropped with a cap of 50). Option (d) would keep SSE flowing; listed as a proposal in `docs/REPORT.md`.

## D-041 A `persistence-events-tiny-*` ringbuffer (capacity 100) for the fill-to-capacity test — NEEDS-REVIEW

- **Choice:** `hazelcast.yaml` adds a wildcard config with capacity 100 and the production TTL and overflow policy. The integration test fills it to capacity with filler items, then runs 220 reserves through a real ticket-service container (`max_pending_background_tasks = 50`) against the real cluster.
- **Why:** filling the real 440,000-item ringbuffer would take most of the test time and evict nothing faster (TTL 600 s). The behaviour under test (`add` returns −1, retry, cap) does not depend on the capacity. Hazelcast picks the most specific wildcard; the test asserts capacity 100.

## D-042 Single-flight covers every concurrent near-cached seat-map read, not only refreshes — NEEDS-REVIEW

- **Context:** a replica cannot tell whether a seat-map read will be served from the near cache or trigger a refresh without doing the per-key `get`s.
- **Choice:** in `HazelcastSeatRepository.read_view`, near-cache mode only, concurrent reads for the same showtime await one shared task (`asyncio.shield`, so a cancelled waiter does not cancel it). The near-cache-off path (`get_all`) is unchanged.
- **Effect:** under concurrency it also coalesces reads that would have been hits, which reduces CPU per request. That goes beyond "refreshes only". It was not intended as an optimization, but the benchmark numbers include it. A joiner can receive a view started up to one read duration before its own arrival (still a view, rule 2).

## D-043 Ownership re-check only for acquire; reservation CAS re-check by exact bytes — APPROVED (owner decision R-29, Phase 6: ownership re-check, exact-bytes re-check, no locking). The sub-choice not to re-check release and sell remains NEEDS-REVIEW. The duplicate-event consequence described below was removed in Phase 8 (D-049)

- **Choice:**
  - Seat acquire returning `False` → `SeatRepository.owns` = `replace_if_same(key, rid, rid)`.
  - Reservation CAS returning `False` → `ReservationRepository.find_written` re-reads the entry and compares `to_string()` with the encoding of the entry this actor wrote. A core helper, `compare_and_set`, wraps every reservation transition and settle in both services.
  - Seat release and sell results are not re-checked. A sell check would need a CAS expecting `"S"`, which I2 forbids, and a release check cannot tell "released by me twice" from "never mine".
- **Verified duplicate (owner note):** unit tests show two actors writing identical bytes both believing they won:
  - `test_two_reapers_writing_identical_bytes_both_believe_they_won_and_duplicate_user_events`: 2 × `reservation.expired`, 1 × `seats.released`;
  - `test_two_identical_completes_in_the_same_millisecond_both_believe_they_won`: 2 × `reservation.paid`, 1 × `seats.sold`;
  - `test_concurrent_starts_in_the_same_millisecond_extend_once_but_both_publish`: one extension, 2 × `payment_started`.
  The Phase 3 test asserting a single `payment_started` for two concurrent starts in the same millisecond was split in two: a different-millisecond race (one event) and a same-millisecond race (two events, the accepted consequence).
- **No locking added**, as instructed.

## D-044 e2e payment refs are unique per call or per run — NEEDS-REVIEW

- **Choice:** refs carry a per-module run id or a uuid (`f"pay-late-{RUN}"`, `_ref(label)`). The SSE payment test uses `sse-*` refs, and the purchase test uses `pay-final-*`, because `pay-{index}` with index 7 collided with `pay-7`.
- **Why:** D-037 made a repeated ref an alarm, and the e2e fixture fails on any alarm. A test must not reuse a real gateway identifier.

## D-045 Member heap measured by attaching from inside the member container — NEEDS-REVIEW

- **Context:** the member image has a JDK runtime but no `jcmd`, and pulling a JDK image failed (registry errors, R-09).
- **Choice:** a throwaway single-file Java program (`com.sun.tools.attach.VirtualMachine` → `executeJCmd("GC.run")` and `GC.heap_info`) was copied into each member and run with the member's own `java`. Not committed; method recorded in `docs/design.md` §3.3 and `docs/risks.md` R-30.

## D-046 Chaos test 11 measures new-showtime visibility after the member rejoins — NEEDS-REVIEW

- **Context:** in one full e2e run, right after test 11 restarted hz2, one replica answered `404 SHOWTIME_NOT_FOUND` for two newly created showtimes that the other replicas served. It recurred across two tests. The most likely mechanism: a missing showtime is near-cached as `None` while `wait_open` polls, and that replica did not receive the invalidation when the loader wrote the entry. Missing keys are near-cached (`docs/hazelcast-client-notes.md` §6).
- **Choice:** after hz2 rejoins, test 11 creates a new showtime every second for `NEAR_CACHE_TTL_SECONDS + 5` and records, for each one, how long the slowest replica took to serve it. It asserts the worst value is at most `NEAR_CACHE_TTL_SECONDS` (the R-02 bound).
- **Result:** not reproduced in 162 probes during Phase 6. Reproduced in 2 of the 3 final Phase 7 e2e runs: the first probe after the rejoin measured 7.99 s and 7.95 s, within the 10 s bound, and every later probe 0.11–0.12 s. Recorded as R-33.

---

## Phase 7 (owner decisions on the Phase 6 report)

## D-047 Separate caps for persistence and SSE background tasks — APPROVED (owner, Phase 7)

- **Choice:**
  - `TaskRunner.spawn` takes a `TaskKind` (`persistence` or `sse`) in both services.
  - `BackgroundTasks` keeps a separate cap, pending count and dropped count per kind, configured by `MAX_PENDING_PERSISTENCE_TASKS` and `MAX_PENDING_SSE_TASKS` (default 10000 each; design §5.10 and §12). `GET /stats/tasks` reports both kinds.
  - The `reservation.confirmed` publish runs inside the persistence task that precedes it, so it shares the persistence budget. It is sent only after the event is durable, as before.
- **Classification:** every spawn site passes its kind explicitly. Unit test `test_every_side_effect_is_spawned_with_its_task_kind` checks all 7 side effects of a reserve, a cancel and an expiry.
- **Integration test** `test_full_ringbuffer_never_blocks_reserve_and_never_stops_sse`. With a full ringbuffer and a persistence cap of 50:
  - persistence pending stays exactly at 50, and 150 then 170 persistence tasks are dropped;
  - a real Redis subscriber receives 200 of 200 and then 20 of 20 `seats.held` events;
  - `sse.dropped` is 0.

## D-048 No rate limit on `/complete`; the gateway callback bounds the payments list — APPROVED (owner, Phase 7)

- **Choice:** not implemented. `docs/auth.md` documents that in production `/complete` is the payment gateway's signed server-to-server callback, not a client route. Each new `payments` entry then corresponds to a real charge.

## Phase 8 (owner decision on R-31)

## D-049 Every reservation write carries `actor` and a fresh `nonce` — APPROVED (owner, Phase 8)

- **Owner decision:** add an actor id (unique per process) and a per-write nonce to the reservation entry, so two actors never write byte-identical entries and exactly one wins every CAS.
- **Implementation choices (NEEDS-REVIEW):**
  - The actor is `"<service>:<uuid>"`, generated once per process at container build.
  - The nonce is a fresh uuid from a **separate** `IdGenerator` for every write: create, transition, settle and a recorded refund.
  - The stamping is done by a core `Writer` in `compare_and_set`, so the exact-bytes re-check (D-043) compares against the stamped bytes and still recognises this actor's own double-applied write. Callers use the stamped entry the CAS returns for their seat effects, persistence snapshots and responses.
  - The consumer ignores both fields; Postgres has no columns for them.
  - Decoding defaults both fields to `""` for entries written before Phase 8.
- **Tests:** the three tests that asserted duplicates now assert exactly one winner and one event:
  - `test_two_reapers_expiring_in_the_same_millisecond_produce_exactly_one_winner_and_one_event` (with a second replica that has its own actor);
  - `test_two_identical_completes_in_the_same_millisecond_have_exactly_one_winner`;
  - `test_concurrent_starts_in_the_same_millisecond_have_one_winner_and_one_event`.
  New test: `test_every_write_carries_the_actor_and_a_fresh_nonce`. The codec contract test includes both fields.
- **Measured:** 0 duplicate `reservation.expired` in two production-stack mass-expiry bursts (R-31).

## Decision status summary (after Phase 8)

| Status | Decisions |
|---|---|
| APPROVED | D-037, D-043 (except its release and sell sub-choice), D-047, D-048, D-049 (the owner decision; its implementation choices are NEEDS-REVIEW) |
| SUPERSEDED | D-020 (by owner decision R-18), D-040 (by D-047) |
| NEEDS-REVIEW | D-001 to D-019, D-021 to D-036, D-038, D-039, D-041, D-042, D-044, D-045, D-046 |

The owner's Phase 6 and Phase 7 decisions themselves (R-30 sizing, R-18, R-17, R-29, R-13 single-flight, the Redis outage test, the benchmark method, the split caps, no rate limiting, Postgres-only uniqueness) are recorded in `docs/design.md`. The entries above that remain NEEDS-REVIEW are my interpretations made while implementing them.
