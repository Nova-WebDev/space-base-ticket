# Final report

Phases 0–8 are done and committed, one commit per phase (`git log`). Phases 6–8 implemented the owner's decisions on the previous reports. This report summarizes what the tests and the benchmark show, what still needs a decision, and what remains unverified.

## Reading order

1. This report.
2. [`docs/design.md`](design.md), with the owner decisions of Phases 6–7: §3.3, §3.4, §3.6, §4, §5.3, §5.8, §5.9, §5.10, §8, §9, §11, §12 and §14.
3. [`docs/decisions.md`](decisions.md): 49 decisions, with a status summary at the end. APPROVED: D-037, D-043 (except its release and sell sub-choice), D-047, D-048, D-049. SUPERSEDED: D-020, D-040. The rest is NEEDS-REVIEW.
4. [`docs/risks.md`](risks.md): read R-36, R-33, R-35, R-32 and R-30 first. R-17, R-18 and R-31 are closed.
5. [`docs/benchmark.md`](benchmark.md): 24 runs, consumer lag and the py-spy profile (Phase 6).
6. [`docs/client-flow.md`](client-flow.md): the product as a client sees it, captured from the running stack.
7. [`docs/auth.md`](auth.md): the no-auth assumption, the plan, and the signed gateway callback for `/complete`.
8. [`docs/api.md`](api.md), [`docs/sse-contract.md`](sse-contract.md), [`docs/hazelcast-client-notes.md`](hazelcast-client-notes.md), [`docs/progress.md`](progress.md).

## What Phase 8 changed (owner decision on R-31)

- **Every reservation write carries `actor` and a fresh `nonce`** (design §3.4; D-049). The actor is unique per process, and the nonce is new for every create, transition, settle and recorded refund, in both services. Two actors can no longer write byte-identical entries, so exactly one wins every CAS (design §4; the "known consequence" is removed).
- **Tests:** the three unit tests that asserted duplicates now assert exactly one winner and one event (racing reapers with separate actors, two identical completes, two starts in the same millisecond). A new test checks that every write carries the actor and a fresh nonce.
- **Re-measured on the production stack** (2 mass-expiry bursts of 900 holds with `SIGKILL` of hz2, all expiring together under 3 reapers):
  - **0 duplicate `reservation.expired`**: 867 events for 867 reservations and 872 for 872. Phase 7 had 497 of 847 duplicated.
  - `seats.released` listed each seat exactly once.
  - 0 "stored entry is ours" re-checks (Phase 7: 3,114). 0 false 409s.
- **New finding (R-36, open):** during the bursts the Redis publisher dropped **626 SSE publishes** across the 3 replicas with `MaxConnectionsError`. redis-py 8.2.0's default non-blocking pool allows 100 connections, and a burst opens more. The subscriber received `seats.held` for 766 of 867 and 815 of 872 accepted reservations. This also explains the Phase 7 `seats.held` gap (757 of 847), which I had wrongly put down to a late subscription. Selling, persistence and expiry are unaffected.

## What Phase 7 changed (owner decisions)

| Item | Result |
|---|---|
| 1. Split the background-task cap | `MAX_PENDING_PERSISTENCE_TASKS` and `MAX_PENDING_SSE_TASKS` (design §5.10 and §12), with per-kind counters. With a full ringbuffer and a persistence cap of 50, a real Redis subscriber received **200 of 200 and then 20 of 20 `seats.held`**. 0 SSE tasks were dropped, 170 persistence tasks were dropped, and persistence pending stayed exactly at the cap. |
| 2. No rate limit on `/complete` | `docs/auth.md`: in production `/complete` is the gateway's signed server-to-server callback, so each `payments` entry is a real charge (D-048, R-35). |
| 3. `payment_ref` uniqueness | Kept Postgres-only (D-037 APPROVED). |
| 4. Member-kill burst re-run | **0 false 409s in 3,600 requests** (4 bursts of 900; Phase 5: 39 of 900). The ownership re-check turned 9 would-be false 409s into successes. 0 orphaned seats. 503s per burst: 8, 28, 54 and 53. |
| 5. Decision statuses | Marked in `docs/decisions.md`, with a summary table. |

## Test totals (final run, fresh test stack)

| Suite | Result |
|---|---|
| `ticket-service-unit` | 93 passed |
| `payment-service-unit` | 44 passed |
| `worker-unit` | 66 passed |
| `ticket-service-integration` | 15 passed |
| `payment-service-integration` | 4 passed |
| `worker-integration` | 13 passed |
| `e2e` (including chaos test 11 and the Redis outage) | 24 passed, 3 consecutive runs |

Total: 259 tests per full run (final Phase 8 run; e2e took 89.45 s, 91.22 s and 90.05 s). Nothing was skipped, and no assertion was weakened. The duplicate-asserting tests were changed to the new owner-decided behaviour.

## Benchmark summary (Phase 6, unchanged)

The benchmark was not re-run in Phase 7. The cap split cannot change these numbers: no background task was dropped in any of the 24 runs. Ranges are over 3 runs per mode on one host.

| Scenario | Near cache on | Near cache off |
|---|---|---|
| Seat map, 500 seats, 50 VUs | 1177.5–1225.1 req/s, p50 33.36–34.09, p99 103.95–110.43 ms | 246.2–249.5 req/s, p50 40.09–77.10, p99 608.81–633.59 ms |
| Seat map, 2500 seats, 20 req/s | p50 33.11–34.02, p99 116.76–120.38 ms | p50 42.74–43.37, p99 85.60–88.74 ms |
| Reserve, hot hall | 1306.4–1412.5 req/s, p99 103.17–109.12 ms | 1376.7–1498.9 req/s, p99 97.36–101.71 ms |
| Reserve, 40 halls | 1598.7–1872.8 req/s, p99 95.28–116.65 ms | 1820.7–1996.4 req/s, p99 86.86–92.70 ms |

- 0 HTTP errors.
- Consumer lag: at most 10,568 events, drained within 2.0 s; 26,545 events and a 19.1 s drain when an expiry burst overlapped.
- Profile at about 400 req/s per replica: the event loop was idle 72.8 % of the time. The busy time went 35.8 % to response building and 16.3 % to near-cache key hashing.

## Phase 7 findings

- **R-31** (duplicate events in a mass expiry, 59 % of reservations) was **resolved in Phase 8**; see above.
- **R-33 reproduced.** In 2 of the 3 final Phase 7 e2e runs, the first showtime created right after hz2 rejoined took **7.99 s and 7.95 s** to be served by the slowest replica (a cached `None` until the TTL). Every later probe took 0.11–0.12 s, and in the Phase 8 runs every probe took 0.11–0.12 s. It fails closed and stays within the 10 s bound, which test 11 asserts. Left as documented, per the owner.

## Open decisions for the owner

1. **R-36: SSE events dropped under bursts (626 in two bursts).** Options, not implemented:
   - **(a)** a `BlockingConnectionPool` with a wait timeout, so publishes queue for a connection instead of failing (the SSE cap of D-047 still bounds the backlog);
   - **(b)** a larger pool (moves the limit; the Redis server's `maxclients` is 10,000 by default);
   - **(c)** one publisher task per process that drains a queue and pipelines publishes (fewest connections, most code).
2. **R-33: stale negative showtime entries after a member rejoin (up to about 8 s measured; bounded by the 10 s TTL).** Options, not implemented:
   - clear the `showtimes` near cache on a member-added event (one cluster listener per replica);
   - re-check a `showtimes` miss on the member. The client's `NearCacheConfig` has no option to skip caching misses (verified: only eviction, in-memory format, `invalidate_on_change`, `max_idle` and `time_to_live`). The adapter would treat a near-cache `None` as unknown and read once through a second, non-near-cached map proxy. That costs one extra round trip, only for showtimes that look missing.
3. **R-35: the gateway callback is documented, not built.** Until auth exists (R-06), `/complete` is open to clients and the `payments` list is unbounded.
4. **Seat-map CPU options (R-13; Phase 6 profile).** Faster serialization without pydantic models, precomputed `Data` keys, or chunked cold reads. Not implemented, as instructed. The replica was idle 72.8 % of the time at the measured load.
5. **Every NEEDS-REVIEW decision in `docs/decisions.md`:** D-001 to D-019, D-021 to D-036, D-038, D-039, D-041, D-042, D-044, D-045, D-046, the release and sell sub-choice of D-043, and the implementation choices of D-049 (actor format, separate nonce generator, stamping inside `compare_and_set`).

## Known gaps beyond design §13

- **D-038: no rolling upgrade.** Entries written before Phase 6 (with `payment`) are not migrated. Deploy between sales.
- **Sustained sale rate.** The ringbuffer sustains 733 events/s (about 250–370 reservations/s). Beyond that, persistence lags and the persistence budget fills (R-32). Not tested at that rate for longer than 30 s.
- **R-32 residue:** when the persistence budget is full, a reservation whose last transition was dropped stays stale in Postgres, and its `reservation.confirmed` is not sent.
- **Benchmark limits:**
  - one host, with k6 on the same CPUs;
  - 3 runs per mode;
  - the ringbuffer size itself was not sampled, only the lag;
  - outbox retries were not counted.
- **Still untested:** the loss of two members, a network partition (split brain), and long GC pauses against the 10 s heartbeat timeout (R-27).
