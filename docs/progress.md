# Progress

Resume after a context reset by reading `CLAUDE.md`, `docs/design.md`, `docs/decisions.md` and this file.

## Phase 0 — Discovery and infrastructure

**Status:** done.

Built:
- `docs/sse-contract.md` from a full read of `sse-gateway/`.
- Hazelcast spike against a real 3-member cluster. Findings are in `docs/hazelcast-client-notes.md`, and two contradictions (C1, C2) were resolved by the owner. The spike was deleted.
- Pinned `hazelcast/hazelcast:5.7.0-slim` and `hazelcast-python-client==5.7.0` (Python 3.14).
- `hazelcast/hazelcast.yaml`: three maps with backup 1 and no TTL, max-idle or eviction; `reservations` indexes; the `persistence-events` ringbuffer plus the `persistence-events-*` wildcard; invalidation batching off; REST limited to health check.
- `docker-compose.yml`: nginx (8080), postgres (own folder), redis, hz1–3, sse-gateway (dev public key mounted), ticket-service ×3, payment-service, worker, all with health checks.
- `nginx/nginx.conf`: the `/api/tickets`, `/api/payments`, `/api/admin` and `/sse` → `/events` routes, SSE proxy settings and shared-zone round robin.
- `docker-compose.test.yml`: project `cinema-test`, Postgres on tmpfs, the same 3-member cluster, test timings, `infra`, `<service>-unit`, `<service>-integration` and `e2e` runners.
- `scripts/gen-dev-keys.sh`, `scripts/mint-dev-token.sh`, `scripts/cluster-status.sh`.
- `docs/auth.md`, `docs/decisions.md`, `docs/risks.md`, `README.md`.
- Placeholder services with `/health` and `X-Service`/`X-Instance` headers.

Tests:
- e2e `test_00_infrastructure.py`: **5 passed**. It covers 3 members, the nginx prefix routes, round robin over 3 replicas, SSE 401 without a token, and user-targeted vs broadcast SSE delivery.
- Acceptance: `docker compose up -d --wait` brought all 12 containers to healthy. `scripts/cluster-status.sh` shows `clusterSize: 3` on every member.

Commit: `4b1124c`.

## Phase 1 — Worker: admin API and loader

**Status:** done.

Built:
- Worker following the Clean Architecture layout. The pure-Python shared kernel `app/kernel/` holds `DomainError`, `Clock`, `IdGenerator`, ISO formatting and `PeriodicTask`.
- Domain `showtime`: entities, `ShowtimeRepository` (Postgres) and `ShowtimeSpace` (Hazelcast) interfaces, and the use cases `CreateShowtime`, `GetShowtime`, `RescheduleShowtime` and `LoadDueShowtimes`.
- Alembic migration `0001` with every design §8 table, plus check constraints and indexes. It runs at container start (`alembic upgrade head && uvicorn`).
- The admin API with full validation and error codes (D-011).
- The loader as a supervised `PeriodicTask` in the lifespan, with clean shutdown. It uses the Postgres claim first (D-009) and the advisory lock (D-010).
- Adapters: async SQLAlchemy plus asyncpg; Hazelcast `showtimes` and `seats` writes (`put_all` chunks of 1000, CAS open with the value just read).
- `docs/api.md` admin section from real captured responses.

Tests:
- `worker-unit`: **53 passed**. They cover validation (11 invalid cases plus bounds), reschedule, get, loader steps, a re-run after a crash at each of the 5 steps, open-in-Hazelcast repair keeping holds, the lock, isolation of a failing showtime, a CAS conflict, and the API codes and shapes.
- `worker-integration`: **6 passed**. They cover the migrations, a sale 2 s ahead that has no Hazelcast entry before its time and is `open` with 120 `"A"` seats after it, reschedule, partial-load recovery, open-in-Hazelcast repair, and the advisory lock.
- Earlier phases: e2e `test_00_infrastructure.py` **5 passed**.

Commit: `f8df895`.

## Phase 2 — ticket-service

**Status:** done.

Built:
- Domain `reservation`.
  - Entities: `Reservation`, `Seat`, `SeatState`, `Showtime`, `ReservationStatus`, events.
  - Interfaces: `ShowtimeRepository`, `SeatRepository`, `ReservationRepository`, `EventPublisher`, `PersistenceOutbox`, `TaskRunner`, `Clock`, `IdGenerator`.
  - Use cases: `GetSeatMap`, `ReserveSeats`, `GetReservation`, `CancelReservation`, `ExpireDueReservations`, `RepairUnsettledReservations`, `PurgeRetainedReservations`, plus the shared `Transitions` and `SideEffects`.
- Reserve writes the held entry first, acquires in sorted order, rolls back on failure or error, and re-checks its deadline (D-015).
- Near cache as design §3.6, with TTL. The seat map uses per-key `get` with `gather` when the near cache is on and `get_all` when it is off (rule 7).
- `BackgroundTasks` keeps references, logs failures and drains on shutdown. The outbox retries with the backoff 1, 2, 4, 8, 16, then 30 s capped.
- Three reaper loops (expire, repair, purge) with up to 20 % jitter in the lifespan.
- Routers, schemas, DI and the global `DomainError` handler.
- `docs/api.md` tickets section with captured responses. `docs/sse-contract.md` §8 lists the published events, with a captured stream.

Tests:
- `ticket-service-unit`: **76 passed**. They cover every path of §5.2–5.6, the rollback on the 3rd of 4 seats, sorted acquisition, entry-before-seat, the stale-view proof (rule 2), deferred side effects, confirm-after-persist, the reaper race (one winner, one event set), repair, purge, the outbox backoff, the task runner, the envelope and the API codes.
- `ticket-service-integration`: **11 passed**, 3 consecutive runs. They cover CAS adapters, exact-token reservation CAS, predicates (isolated map), the ringbuffer outbox, near-cache staleness across two clients (< 1 s), served-from-near-cache hits, the poisoned near cache refusing a reservation, the TTL config, crash mid-reserve cleaned by the reaper, crash-before-seat-effects repaired, and the Redis publisher.
- `e2e`: **13 passed**, 3 consecutive runs. This is test_00 (5) plus tests 1, 2, 3, 7, 8 (×2, D-017) and 9 (seats.*, confirmed, expired), and every replica showing a hold within 1 s through nginx.
- Earlier phases: `worker-unit` 53 passed, `worker-integration` 6 passed.
- Bug found by a test and fixed: a reaper that lost the expire CAS counted the expiry as its own (`Outcome.won`).

Commit: `caefdf6`.

## Phase 3 — payment-service

**Status:** done.

Built:
- Its own copy of the reservation entity (`payment/core/entities`) and its own Hazelcast adapter. No code is imported from ticket-service.
- `StartPayment` and `CompletePayment` exactly as §5.7–5.8, with every idempotent branch and the CAS-lost re-read loop (D-020 to D-023).
- Background side effects with the same outbox backoff and Redis publisher contract.
- Router, schemas, DI, error handler and `INVALID_PAYMENT_REQUEST` (D-011).
- nginx now re-resolves upstreams (D-024). This bug was found by the e2e run after a rebuild.
- `docs/api.md` payments section with captured responses. `docs/sse-contract.md` payment events.

Tests:
- `payment-service-unit`: **37 passed**. They cover every branch of §5.7–5.8: one extension, a concurrent start loser, sold, ended, due held, due paying, the 1 ms boundaries, sale, idempotent repeat, a different ref, not started, late refund, idempotent late refund, a refund for ended reservations, deadline equality, lost CASes in both directions, invalid refs, ownership, and API shapes.
- `payment-service-integration`: **4 passed**. They cover 10 truly concurrent starts extending once on the real cluster, a sale with seats `"S"`, a late refund with seats `"A"`, and outbox items in the ringbuffer.
- `e2e`: **18 passed**, 3 consecutive runs. Phase 2's 13 plus tests 4, 5, 6 (200 reservations at the deadline while reapers run; each ends sold, or expired with a refund; space consistency check; both outcomes occurred), 7 (real purchase) and 9 (payment events and audiences).
- Earlier phases: `ticket-service-unit` 76, `ticket-service-integration` 11, `worker-unit` 53, `worker-integration` 6. All pass.

Commit: `a10c735`.

## Phase 4 — Worker: persistence consumer

**Status:** done.

Built:
- Domain `persistence` in the worker: event parsing, `EventSource`, `PersistenceStore`, `Sleeper`, and `ConsumePersistenceEvents`.
- The consumer is a `SupervisedTask` in the worker lifespan with clean shutdown. It does the following:
  - loads the stored offset and reads `read_many(last+1, 1, PERSIST_BATCH_MAX)`;
  - applies one transaction per batch: version-guarded upserts of `reservations`, `sold_seats` on sold snapshots, `payments` when present, and the offset;
  - detects gaps and sequence regressions (D-027) and records invariant violations (D-025, D-026);
  - retries a failed batch with backoff without advancing.

Tests:
- `worker-unit`: **64 passed** (11 new consumer tests). They cover version ordering, duplicates, a double sale recorded while consumption continues, gap handling, retry without advancing (offset unchanged during 6 failures, backoff 1, 2, 4, 8, 16, 30), resume from the stored offset, batch size, malformed items, payment conflicts and sequence regression.
- `worker-integration`: **12 passed** (6 new). They cover the version guard, duplicates and payments on real Postgres, a double sale in the same transaction, an unapplicable event, a ringbuffer drain with resume from the stored offset, the lifespan consumer and the offset reset.
- `e2e`: **19 passed**, 3 consecutive runs. They add the Postgres checks for tests 2 (all reservations match the space after drain), 3 (expired), 5 (payments `refunded`) and 6 (`sold_seats` and `payments` match the outcomes), and test 10 (worker stopped, 3 sales, worker started, Postgres catches up from the stored offset). An autouse fixture asserts after **every** e2e test that the consumer drained and `invariant_violations` is empty.
- Earlier phases re-run: `ticket-service-unit` 76, `ticket-service-integration` 11, `payment-service-unit` 37, `payment-service-integration` 4. All pass.

Commit: `4bca217`.

## Phase 5 — Chaos, benchmark, docs

**Status:** done. The session resumed after a context reset. `git status` was clean at `9a0ea31 WIP phase 5`, so nothing needed recovering.

Built:
- **Reserve rollback hardening.** D-029 follow-up: every attempted seat is released independently, and the entry is removed only if every release returned. D-032: the seat whose acquire returned `False` is released too, because a member can apply a CAS twice during failover. Releases are always `replace_if_same(key, reservation_id, "A")`.
- **Failover latency.** D-030 was verified. D-033 sets the client `operation_backup_timeout` to 2 s, which removed a 15 s tail.
- **Chaos test 11.** It allows `{202, 409, 503}`, requires every 503 to be `SPACE_UNAVAILABLE`, and requires the slowest request to be below 13 s (asserted after the invariant checks). It also measures R-02: every replica must show the converged seat map within `NEAR_CACHE_TTL_SECONDS`.
- `GET /stats/near-cache` (D-034).
- **Benchmark.** `loadtest/` holds the k6 scenarios (`seatmap`, `reserve_hot`, `reserve_spread`, `ttl`), plus `bench.sh`, `summarize.py` and the README. `docs/benchmark.md` has the raw numbers, with the near cache on and off.
- **`docs/client-flow.md`**, generated from the live stack by `scripts/capture-client-flow.sh` (D-035).
- **Doc updates:**
  - `docs/api.md`: a captured 503 `SPACE_UNAVAILABLE`, and the false-409 note.
  - `docs/hazelcast-client-notes.md` §9: the failure facts.
  - `README.md`: rewritten, with a mermaid diagram.
  - `docs/REPORT.md`: new.
- **New findings recorded:** R-29 (double execution, false 409s) and R-30 (the persistence ringbuffer fills at 200,000 events per hour, found after the benchmark).

Tests (final run on a fresh test stack):
- `ticket-service-unit` **81 passed** (77 → 81: 4 new rollback tests); `payment-service-unit` **37 passed**; `worker-unit` **64 passed**.
- `ticket-service-integration` **12 passed** (1 new: near-cache statistics); `payment-service-integration` **4 passed**; `worker-integration` **12 passed**.
- `e2e` **20 passed** in each of 3 consecutive runs (59.99 s, 59.43 s, 62.30 s).
- Chaos test 11: 11 consecutive passes since the D-032 and D-033 fixes (8 standalone runs, then the 3 full e2e runs). Slowest request 9.44–10.93 s; 0–4 of 300 requests got a 503 per run; 0 stale seat-map responses after convergence.

Bugs found in this phase and fixed:
- an orphaned seat after a double-applied acquire (D-032);
- a 15 s failover tail (D-033);
- `bench.sh` running the "near cache off" mode with the near cache on (caught by the near-cache counters; the run was discarded).

Commit: see `git log` ("Phase 5: chaos, benchmark, docs").

## Phase 6 — Owner decisions on REPORT.md

**Status:** done. Autonomous mode. Every owner decision is in `docs/design.md`, and every interpretation I had to choose is recorded (D-036 to D-046).

Built:
- **R-30, ringbuffer.**
  - Measured the mean serialized event (422.1 B over 13,930 real events) and the member heap per stored item (485–495 B, 150,000 items, `GC.run` + `GC.heap_info` via attach).
  - Capacity 440,000 and TTL 600 s keep the ringbuffer at ≤ 25 % of the 1 GiB heap (worst case 24.6 %). The maximum sustained rate is 733 events/s.
  - Background tasks are capped per process (`MAX_PENDING_BACKGROUND_TASKS`, drop new work, `GET /stats/tasks`).
  - Fill-to-capacity integration test.
- **R-18:** `PAYMENT_NOT_STARTED` is removed. `complete` on `held` sells it, or expires it with a refund if it is due.
- **R-17:**
  - `payments` list on the entry; every `payment_ref` is recorded once; a second ref after a refund gets its own refund and event; a new ref on a sold reservation is refunded with 409 `ALREADY_PAID`.
  - Worker migration `0002` keys `payments` by `payment_ref`; the consumer inserts every ref, and conflicts become violations.
- **R-29:** a `False` seat acquire is re-checked with `replace_if_same(key, rid, rid)`. A `False` reservation CAS is re-checked by exact stored bytes (`compare_and_set`, both services). Duplicate events from identical bytes were verified by tests and documented (R-31).
- **R-13:** single-flight seat-map reads per showtime per replica, and a py-spy profile of the 500-seat scenario.
- **Redis outage e2e test.**
- **Benchmark:** a fresh cluster per mode, 3 runs per mode, consumer lag sampled during every run; `docs/benchmark.md` replaced.
- **Chaos test 11** also measures new-showtime visibility after the member rejoins (D-046, R-33).
- **Docs:**
  - `docs/client-flow.md` regenerated from the live stack, with a new section 6 for the payment paths;
  - `docs/api.md` payment and reservation examples re-captured;
  - `docs/sse-contract.md`, `docs/hazelcast-client-notes.md`, `docs/risks.md` (R-31 to R-35), `README.md`, `loadtest/README.md`.

Tests (final run on a fresh test stack):
- `ticket-service-unit` **89 passed** (81 → 89); `payment-service-unit` **44 passed** (37 → 44); `worker-unit` **66 passed** (64 → 66).
- `ticket-service-integration` **15 passed** (12 → 15: full ringbuffer, ownership CAS, `find_written`); `payment-service-integration` **4 passed**; `worker-integration` **13 passed** (12 → 13: payments primary key and migration version).
- `e2e` **24 passed** in each of 3 consecutive runs (90.40 s, 89.95 s, 90.94 s). It is 20 → 24 with the 3 payments-by-ref tests and the Redis outage test.
- **Chaos test 11** in the final runs: slowest request 9.45–10.51 s; after the rejoin, every new showtime was served by all replicas within 0.11–0.12 s.
- **Redis outage:** 10 of 10 purchases succeeded (202/200/200), the slowest in 16–17 ms; SSE recovered after Redis returned.

Changed or split tests (behaviour changed by owner decisions, not weakened):
- `test_complete_without_start_*` (expected 409 `PAYMENT_NOT_STARTED`) were replaced by tests that a held reservation sells, or is refunded if due.
- `test_acquire_retried_by_a_member_after_it_applied_reports_false_and_is_still_released` (expected 409) was replaced by `..._is_verified_as_owned_and_continues` (R-29 decision).
- `test_concurrent_start_loser_rereads_and_returns_the_winners_deadline` was split into a different-millisecond race (one event) and a same-millisecond race (one extension, two events; R-31).
- e2e payment refs were made unique (D-044) after the new global key exposed reuse.

Commit: see `git log` ("Phase 6: owner decisions").

## Phase 7 — Owner decisions on the Phase 6 report

**Status:** done. Autonomous mode.

Built:
- **Split background-task caps (D-047).** `TaskKind` on `spawn`, with `MAX_PENDING_PERSISTENCE_TASKS` and `MAX_PENDING_SSE_TASKS` (design §5.10 and §12), and per-kind counters on `GET /stats/tasks`, in both services. The full-ringbuffer integration test now subscribes to Redis and asserts that SSE keeps flowing.
- **`/complete` as the signed gateway callback**, documented in `docs/auth.md`. No rate limit (D-048).
- **`payment_ref` uniqueness** stays Postgres-only (D-037 approved).
- **Member-kill burst re-run** on the production stack (`HOLD_SECONDS=20`), 4 bursts of 900 single-seat reserves with `SIGKILL` of hz2 at request 300:
  - **0 false 409s in 3,600 requests** (Phase 5: 39 of 900);
  - the ownership re-check fired 9 times in bursts 1–3;
  - 0 orphaned seats after expiry;
  - 503: 8, 28, 54 and 53 per burst.
- **The same bursts measured R-31 in a mass expiry.** 497 of 847 reservations (59 %) received duplicate `reservation.expired` events (1,451 events, at most 3 each). `seats.released` listed each seat exactly once. R-31 is raised to medium.
- **Decision statuses:** APPROVED for D-037, D-043 (except its release and sell sub-choice), D-047 and D-048; SUPERSEDED for D-020 and D-040. There is a summary table at the end of `docs/decisions.md`.

Tests (final run on a fresh test stack):
- `ticket-service-unit` **92 passed** (89 → 92: kind-split cap tests and task-kind classification); `payment-service-unit` **44 passed**; `worker-unit` **66 passed**.
- `ticket-service-integration` **15 passed**: the full-ringbuffer test now asserts 200 of 200 and 20 of 20 `seats.held` published, 0 SSE drops, and persistence pending exactly at the cap of 50. `payment-service-integration` **4 passed**; `worker-integration` **13 passed**.
- `e2e` **24 passed** in each of 3 consecutive runs (92.03 s, 90.32 s, 90.65 s).
- **Chaos test 11:** slowest request 10.13–10.94 s.
- **Rejoin visibility:** the first probe after the rejoin took 7.99 s and 7.95 s in runs 1 and 3 (R-33 reproduced, within the 10 s bound); every other probe took 0.11–0.12 s.
- **Redis outage:** 10 of 10 purchases succeeded, the slowest in 15–18 ms.

Commit: see `git log` ("Phase 7: owner decisions").

## Phase 8 — Owner decision on R-31

**Status:** done.

Built:
- **Actor and nonce on every reservation write (D-049).** `Reservation.actor` (`"<service>:<uuid>"`, one per process) and `Reservation.nonce` (a fresh uuid from a separate generator for every create, transition, settle and recorded refund), stamped by a core `Writer` inside `compare_and_set`, in both services. Codecs carry both fields; the consumer ignores them.
- **Design:** §3.4 documents the fields. In §4 the "known consequence" is replaced by "exactly one winner", and §4.1 is updated.
- **Docs:** `docs/sse-contract.md` no longer describes duplicates as expected. Client rule 4 is updated in `scripts/capture-client-flow.sh`, and `docs/client-flow.md` was regenerated from the live stack.
- **Mass-expiry burst re-run** on the production stack (`HOLD_SECONDS=20`), 2 bursts of 900 with `SIGKILL` of hz2:
  - **0 duplicate `reservation.expired`**: 867 for 867 and 872 for 872 (Phase 7: 497 of 847 duplicated);
  - 0 "stored entry is ours" re-checks (Phase 7: 3,114);
  - 0 false 409s; the ownership re-check fired 14 times.
- **New finding R-36:** the Redis publisher drops SSE events under bursts (`MaxConnectionsError`, a redis-py 8.2.0 default pool of 100 connections). There were 626 dropped publishes across 3 replicas in the two bursts. Recorded, not fixed (owner decision).

Tests (final run on a fresh test stack):
- `ticket-service-unit` **93 passed** (92 → 93: `test_every_write_carries_the_actor_and_a_fresh_nonce`; the duplicate test now asserts one winner); `payment-service-unit` **44 passed** (2 duplicate tests now assert one winner and one event); `worker-unit` **66 passed** (test items carry `actor` and `nonce`).
- `ticket-service-integration` **15 passed**; `payment-service-integration` **4 passed**; `worker-integration` **13 passed**.
- `e2e` **24 passed** in each of 3 consecutive runs (89.45 s, 91.22 s, 90.05 s).
- **Chaos test 11:** slowest request 9.60–10.39 s; every rejoin probe 0.11–0.12 s.

Commit: see `git log` ("Phase 8: actor and nonce on reservation writes").

## Phase 9 — Owner decision on R-36 (queued SSE publisher)

**Status:** IN PROGRESS, committed as "WIP phase 9" because the usage limit was reached.

Done:
- `QueuedRedisPublisher` in both services (`infrastructure/redis/event_publisher.py`):
  - a bounded `asyncio.Queue` (bound = `MAX_PENDING_SSE_TASKS`) drained by one consumer over a single long-lived connection (pool `max_connections=1`);
  - a single `publish` when one message is waiting, a non-transactional pipeline (up to 500) when several are; FIFO order kept;
  - a full queue drops and counts (`dropped_full`); a publish while disconnected drops and counts (`dropped_disconnected`), and so does every queued event when the connection fails;
  - reconnect backoff 1, 2, 4, 8, 16, then 30 s;
  - `GET /stats/tasks` reports `{"persistence": ..., "sse": ...}`.
- `EventPublisher.publish` is now synchronous (non-blocking enqueue). SSE no longer goes through the task runner, and the runner keeps only the persistence cap (`MAX_PENDING_PERSISTENCE_TASKS`). `TaskKind` was removed.
- Unit tests:
  - `ticket-service-unit` **95 passed** and `payment-service-unit` **49 passed**;
  - new publisher tests in both services: order and pipelining, the queue bound, disconnect drops with the backoff schedule and reconnect, publishing before the first connection;
  - two ticket tests now assert that SSE is enqueued synchronously while persistence stays in the background.
- Integration tests (test stack): `ticket-service-integration` **15 passed**. The real Redis test shows 300 of 300 in order over exactly 1 connection, with 0 drops; the full-ringbuffer test shows 200 of 200 and 20 of 20 `seats.held` with 0 SSE drops. `payment-service-integration` **4 passed**.

Remaining:
1. Run `worker-unit`, `worker-integration` and e2e (3 runs) on a fresh stack. The Redis outage e2e test must still pass, and SSE recovery now depends on the publisher's backoff.
2. Re-run the member-kill expiry bursts on the production stack (`HOLD_SECONDS=20`; `scratchpad` scripts `capture503.sh` and `count_events.py` must be recreated) and record the SSE drop count in `docs/risks.md` R-36 (target 0 with Redis healthy), using `[sse] dropped` log lines and `/stats/tasks`.
3. Docs:
   - `docs/design.md` §5.10 and §12: the queued publisher, and `MAX_PENDING_SSE_TASKS` as the queue bound;
   - `docs/decisions.md`: a new D-050 (APPROVED) with its implementation choices;
   - `docs/sse-contract.md`: publisher section;
   - `docs/risks.md` R-36;
   - `docs/REPORT.md`.
4. Final commit "Phase 9: queued SSE publisher".
