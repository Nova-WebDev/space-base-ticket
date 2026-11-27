# Phases — prompts for Claude Code

Give Claude Code one phase at a time. Each phase ends with: run the tests, then stop and report. Do not start the next phase until the owner says so.

---

## Phase 0 — Discovery and infrastructure

Read `CLAUDE.md` and `docs/design.md` completely.

1. Read `sse-gateway/` fully. Write `docs/sse-contract.md`: the Redis channels it subscribes to, the message envelope it expects, how it targets one user versus all clients, and whether it supports topics. Then map each event from design §7 onto that contract. Do not modify `sse-gateway/`.
2. Pin a Hazelcast member image version (5.x) and a compatible `hazelcast-python-client` version. Write a throwaway spike (in `scripts/spike/`, deleted at the end of the phase) against a real 3-member cluster, and record verified facts in `docs/hazelcast-client-notes.md`:
   - Does the installed client expose a native asyncio API? Does it support near cache? If not, how do you bridge its non-blocking futures to asyncio without blocking the loop?
   - Exact method names and behavior of `replace_if_same`, `remove_if_same`, `put_if_absent`, `get_all` and `put_all`.
   - Does `replace_if_same` with a `HazelcastJsonValue` read back from `get` succeed? Does it fail if the stored value changed?
   - Do predicate queries on `HazelcastJsonValue` fields work, including `in` on `status`, `<=` on `expires_at` and the boolean `settled`? Do the indexes apply?
   - Ringbuffer `add` with overflow policy FAIL, `read_many`, `head_sequence` and `tail_sequence`.
   - Near cache: does invalidation reach another client within 1 s with the batching settings from design §3.5? What are the exact property names for this version?
   - Does the near cache cache missing keys?

   If any fact contradicts the design, stop and report before continuing.
3. Create the root folders. Write `docker-compose.yml` with `nginx`, `postgres` (own folder: config and init scripts), `redis`, `hz1`, `hz2` and `hz3` (configured from `hazelcast/hazelcast.yaml`), `sse-gateway`, `ticket-service` (3 replicas), `payment-service` and `worker`. Placeholder services may be minimal for now. Add health checks.
4. Write `nginx/` config with the routes from design §9, the SSE proxy settings, and round-robin across the ticket-service replicas.
5. Write `docker-compose.test.yml`: an isolated project, Postgres on tmpfs, the same 3-member cluster, test env values (`HOLD_SECONDS=3`, `PAYMENT_EXTENSION_SECONDS=3`), `<service>-unit` runners and an `e2e` runner.
6. Write `docs/auth.md`: today the user is identified by `X-User-Id` with no verification. Explain why that is unsafe in production, and the plan: verify a JWT at nginx or a gateway, derive the user id from the token, reject any client-supplied `X-User-Id`, and carry permission grants in the JWT so there are no per-request lookups. Also explain where it would plug into each service (one dependency in `di/`, no change to `core/`).
7. Acceptance for this phase: `docker compose up` forms a 3-member cluster (shown by member logs or a script), nginx routes to placeholders, and the spike findings are documented.

Stop and report.

---

## Phase 1 — Worker: admin API and loader

1. Worker skeleton following the service layout in `CLAUDE.md`. Domain `showtime`.
2. Alembic migrations for every table in design §8.
3. Admin API (design §9) with full validation and error codes.
4. Loader loop (design §5.1) as a supervised background task in the worker lifespan, with clean shutdown.
5. Hazelcast adapter for `showtimes` and `seats` writes. Postgres repository using async SQLAlchemy.
6. Tests:
   - unit: validation, every loader step including re-run after a crash at each step (fake clock, fake repos)
   - integration: create a showtime with `sale_opens_at` 2 s ahead. Before that time, Hazelcast has no entry. After it, the showtime is `open` and `rows × cols` seats are `"A"`.
7. Update `docs/api.md` (admin section).

Stop and report.

---

## Phase 2 — ticket-service

1. Domain `reservation`. Entities: `Reservation`, `Seat`, `Showtime`, `ReservationStatus`, `SeatState`. Interfaces: `ShowtimeRepository`, `SeatRepository`, `ReservationRepository`, `EventPublisher`, `PersistenceOutbox`, `Clock`, `IdGenerator`.
2. Use cases: `GetSeatMap`, `ReserveSeats`, `GetReservation`, `CancelReservation`, `ExpireDueReservations`, `RepairUnsettledReservations`, `PurgeRetainedReservations`. Implement them exactly as design §5.2–5.6 describes. Reserve must write the reservation entry before acquiring any seat, acquire seats in sorted order, and roll back on failure.
3. Near cache configured exactly as design §3.6. Prove with a test that no use case makes a correctness decision from a near-cached read: the CAS path must use member-side operations.
4. Background side effects: a small task runner that keeps references to its tasks, logs failures, and drains on shutdown. The persistence add uses the backoff from design §5.3. Handlers return before any Redis or ringbuffer call completes.
5. The reaper loops (expire, repair, purge) run in the lifespan with jitter.
6. Routers, schemas, DI and the global `DomainError` handler.
7. Tests:
   - unit: every path in design §5.2–5.6 and §14 unit list
   - integration: the near-cache staleness test, plus a test that a crash mid-reserve gets cleaned up by the reaper
   - e2e: tests 1, 2 (without Postgres checks yet), 3 (without Postgres), 7, 8, and 9 for `seats.*` and `reservation.confirmed` and `reservation.expired`
8. Update `docs/api.md` (tickets section) and `docs/sse-contract.md`.

Stop and report.

---

## Phase 3 — payment-service

1. Its own copy of the reservation entity and its own Hazelcast adapter, following the contract in design §3. No code imported from ticket-service.
2. Use cases: `StartPayment`, `CompletePayment`, implemented exactly as design §5.7–5.8, including every idempotent branch and the CAS-lost loop.
3. Tests:
   - unit: every branch in §5.7–5.8. One extension only. Late complete gives refund. Repeating complete returns the stored outcome.
   - e2e: tests 4, 5, 6, and 9 for `payment_started`, `paid` and `payment_failed`
4. Update `docs/api.md` (payments section) and `docs/sse-contract.md`.

Stop and report.

---

## Phase 4 — Worker: persistence consumer

1. Consumer loop exactly as design §5.9: stored offset, one transaction per batch, version-guarded upserts, gap detection, invariant-violation recording, retry without advancing.
2. Tests:
   - unit: version ordering, duplicate events, gap handling, retry without advancing
   - e2e: Postgres checks for tests 2, 3 and 5, plus test 10 (worker restart catch-up). `invariant_violations` must be empty after every e2e test.

Stop and report.

---

## Phase 5 — Chaos, benchmark, docs

1. `scripts/chaos-kill-member.sh` and e2e test 11.
2. `loadtest/` with k6 scenarios (design §15) and a README with exact commands.
3. Run the benchmark with the near cache on and off. Write `docs/benchmark.md` with the raw numbers.
4. Write `docs/client-flow.md`: a complete purchase using only curl and `curl -N` on `/sse`, showing every request, every response body and every SSE event in order. Cover the paths:
   - happy path
   - seat conflict
   - cancel
   - hold expiry
   - late payment with refund
   - SSE reconnect
5. Review every doc against the running system. Every example in `docs/api.md` must be a real captured response.
6. `README.md`: what this is, the architecture diagram (mermaid), how to run, how to test, how to benchmark, and links to all docs.

Final report: test totals per suite, benchmark summary, any known gaps beyond design §13.
