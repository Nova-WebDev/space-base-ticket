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

**Status:** IN PROGRESS. Stopped by the owner mid-phase and committed as "WIP phase 5". No tests were run after the last chaos run described below.

### Done
- `scripts/chaos-kill-member.sh kill|start|status [hz1|hz2|hz3]`. It uses the `docker` CLI, or the Docker API over the socket with curl. It honours `COMPOSE_PROJECT_NAME`.
- `e2e/tests/test_05_chaos.py` (test 11) is written. It runs 300 overlapping 1–6-seat reservations in a 10×10 hall, paced over about 1.2 s, and kills hz2 after 0.3 s. It then checks:
  - status codes;
  - space consistency (snapshot checker);
  - all seats released after expiry;
  - every winner `expired`;
  - Postgres matching the space after drain;
  - restart of hz2 and the cluster back at 3 members;
  - the autouse fixture: an empty `invariant_violations` table.
- Bugs found while building test 11, all fixed in code:
  - **In-flight seat leak on reserve rollback** (D-029, R-24). Fixed, with unit test `test_lost_response_after_a_member_applied_the_cas_still_releases_that_seat`. `ticket-service-unit` gave **77 passed** after the fix.
  - **Failover stall of more than 30 s after a member kill** (D-030, R-25). Member heartbeat is now 1 s with a 10 s timeout, the client `heartbeat_timeout` is 10 s, and `HazelcastError` maps to `503 SPACE_UNAVAILABLE` in ticket-service and payment-service. **Not yet verified.**
  - **Integration-test data leaking into the stack's persistence** (D-031, R-28). Fixed with `RESERVATIONS_MAP`. On a fresh stack, `ticket-service-integration` gave **11 passed** and `payment-service-integration` gave **4 passed**.
- The k6 image `grafana/k6` was pulled locally.

### Last test result (not passing)
- `e2e tests/test_05_chaos.py`: **1 failed**. The assertion `set(codes) <= {202, 409, 500}` failed with `{409: 271, 202: 28, 503: 1}`. The 503 is the new D-030 mapping, and the test still expects the old 500. The checks after that line did not run in that attempt.

### Not re-run since the Phase 5 code changes
- `worker-unit`, `worker-integration`, `payment-service-unit` and the full `e2e` suite were not re-run after the D-030 changes (heartbeat settings, 503 handler, `RESERVATIONS_MAP` setting). Their last results were green at the Phase 4 commit.

### Remaining in Phase 5
1. Change test 11's allowed status set to `{202, 409, 503}`. Then re-run test 11 on a fresh stack (`down -v`, `up --build infra`) until it passes, and check that no request exceeds the client timeout after D-030. If it is flaky, find the cause.
2. Re-run every suite: 3 unit, 3 integration and the full e2e, several times for stability.
3. `loadtest/` k6 scenarios (design §15): seat-map read throughput and latency; reserve under contention (hot hall); reserve without contention (many halls). Add a `/stats` near-cache hit counter, or an equivalent, to show zero network calls on the seat-map path. Write `loadtest/README.md` with the exact commands.
4. Run the benchmark with `NEAR_CACHE_ENABLED=true` (per-key `get`) and `false` (`get_all`). Write `docs/benchmark.md` with the machine specs and raw p50, p95, p99, req/s and error rate.
5. `docs/client-flow.md`: a curl and `curl -N /sse` walkthrough with real captured output covering the happy path, seat conflict, cancel, hold expiry, late payment with refund and SSE reconnect. It must state the at-most-once rule and re-fetch on reconnect. A script with short `HOLD_SECONDS` is planned for reproducible captures.
6. Review every doc against the running system. `docs/api.md` needs the new `503 SPACE_UNAVAILABLE` response captured and documented.
7. `README.md`: what the system is, a mermaid architecture diagram, how to run, test and benchmark, and links to every doc.
8. `docs/REPORT.md`: test totals per suite, the benchmark summary, every NEEDS-REVIEW decision with a link, top risks and a reading order.
9. Commit Phase 5.
