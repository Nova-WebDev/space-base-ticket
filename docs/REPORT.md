# Final report

Phases 0–5 are done and committed, one commit per phase (`git log`). This report summarizes what the tests and the benchmark show. It lists what needs an owner decision and what remains unverified.

## Reading order

1. This report.
2. [`docs/decisions.md`](decisions.md): 35 decisions, all marked NEEDS-REVIEW. The most consequential are D-029, D-032, D-030, D-033, D-017, D-020 and D-021.
3. [`docs/risks.md`](risks.md): read R-30, R-29, R-24, R-25 and R-02 first.
4. [`docs/benchmark.md`](benchmark.md): the raw numbers.
5. [`docs/client-flow.md`](client-flow.md): the product as a client sees it, captured from the running stack.
6. [`docs/api.md`](api.md), [`docs/sse-contract.md`](sse-contract.md), [`docs/hazelcast-client-notes.md`](hazelcast-client-notes.md), [`docs/auth.md`](auth.md), [`docs/progress.md`](progress.md).

## What was proven

- **No double booking under contention or member loss.** The test suite found none:
  - e2e 1: 500 concurrent requests for one seat gave exactly one 202.
  - e2e 2: 300 overlapping 1–6-seat requests kept the space and Postgres consistent.
  - e2e 6: 200 payments at the deadline while reapers ran each ended sold, or expired with a refund.
  - e2e 11: SIGKILL of a member during e2e 2's load preserved every invariant in 11 consecutive runs.
  - The e2e fixture checks `invariant_violations` after every test, and it stayed empty in every run.
- **No database I/O on the request path.** ticket-service has no Postgres code at all. Ringbuffer and Redis calls run only in background tasks (unit-tested with deferred task runners).
- **The seat map is served from memory.** In the constant-rate 2500-seat benchmark, 98.3 % of seat lookups were near-cache hits. The only misses were one full refresh per replica every 10 s (the TTL): exactly 37,500 = 2500 × 3 × 5.

## Test totals (final run, fresh test stack)

| Suite | Result |
|---|---|
| `ticket-service-unit` | 81 passed |
| `payment-service-unit` | 37 passed |
| `worker-unit` | 64 passed |
| `ticket-service-integration` | 12 passed |
| `payment-service-integration` | 4 passed |
| `worker-integration` | 12 passed |
| `e2e` (incl. chaos test 11) | 20 passed, 3 consecutive runs |

Total: 230 tests per full run. Nothing was skipped, and no assertion or timeout was weakened. Test 11 gained assertions in this phase: allowed codes `{202, 409, 503}`, every 503 being `SPACE_UNAVAILABLE`, the slowest request below 13 s, and the near-cache convergence bound.

## Benchmark summary

One host (Ryzen AI 9 HX 370, 24 threads, 62 GiB RAM) runs the whole stack and k6. All requests go through nginx to 3 single-process ticket-service replicas. One run per mode. Two runs of the same mode differed by up to about 11 % in throughput and 27 % in p50. Full table: `docs/benchmark.md`.

| Scenario | Near cache on | Near cache off |
|---|---|---|
| Seat map, 500 seats, 50 VUs | 352.3 req/s, p50 86.73 / p95 368.88 / p99 493.28 ms | 249.9 req/s, p50 50.90 / p95 579.31 / p99 617.38 ms |
| Seat map, 2500 seats, 20 req/s | p50 34.18 / p95 83.97 ms | p50 47.58 / p95 166.79 ms |
| Reserve, hot 50-seat hall, 50 VUs | 1320.7 req/s, p50 22.99 / p99 109.94 ms | 1372.2 req/s, p50 20.25 / p99 107.94 ms |
| Reserve, 40 halls, no contention | 1876.2 req/s, p50 20.24 / p99 91.13 ms | 1811.8 req/s, p50 20.24 / p99 97.41 ms |

- 0 HTTP errors in all 8 runs.
- Near-cache TTL cost (R-13, R-14): cold 2500-seat map 44–182 ms against a 34 ms median. At each 10 s TTL boundary, one slow request per replica (105–160 ms). The refresh costs 750 member `get`s per second for one 2500-seat hall.
- The persistence ringbuffer was full during the reported run (R-30). The request-path numbers include failing background retries.

## Failover (member SIGKILL)

- Requests touching the dead member's partitions stall until the member is removed, about 10.9 s after its last heartbeat. The slowest request was 9.44–10.93 s over 11 runs (D-030 and D-033; it was more than 30 s at the start of the phase and 15 s before D-033).
- 0–4 of 300 requests per run got `503 SPACE_UNAVAILABLE`.
- **Stale seat maps after a member loss (R-02):** after the space converged, all 3 replicas served a correct map on the first poll in every run, with 0 stale responses. Lost invalidations were not observed. The 10 s TTL bound is asserted but was never exercised.

## Open decisions for the owner

1. **R-30, high: the persistence ringbuffer fills at 200,000 events per hour.**
   - The design §3.3 config is capacity 200000, overflow `FAIL` and TTL 3600 s. Consumed items still occupy the ringbuffer for an hour.
   - The benchmark filled it: Postgres stopped advancing (25,942 reservations stuck `held`), outboxes retried forever, and `reservation.confirmed` stopped being sent. Sustained capacity is about 55 events/s, against more than 1,300 reserve req/s measured.
   - Options: a larger capacity, a much shorter TTL, or overflow `OVERWRITE` relying on the existing gap detection (D-027).
   - Not changed, because it is the data contract.
2. **R-17, unchanged: a second payment after a refund.** A different `payment_ref` arriving after `PAYMENT_TOO_LATE` gets the stored body of the first payment, so the second payment's money is not recorded for refund. Proposed: store a list of refunds, or emit a refund event per incoming ref.
3. **R-18 / D-020, unchanged: payment without `/start`.** The first `complete` on a `held` reservation returns 409 `PAYMENT_NOT_STARTED` without recording the money. Should it be refunded on the first call?
4. **R-29: false 409s during failover.** A member can apply a seat CAS twice during failover, so a reserve sees `False` for a seat it actually took. D-032 releases that seat (verified: no orphan after a 900-request burst with a member kill), but 39 of those 900 requests got a false `409 SEATS_UNAVAILABLE`. Proposed fix, not implemented: after a `False`, issue `replace_if_same(key, rid, rid)`. That is a member-side CAS that is `True` only if the reservation owns the seat, so rule 2 still holds. If it is `True`, continue instead of failing. The cost is one extra CAS per genuine conflict.
5. **Every NEEDS-REVIEW decision in `docs/decisions.md`** (D-001 to D-035). New in Phase 5:
   - D-032: release the seat whose acquire returned `False`; one extra CAS per 409.
   - D-033: client `operation_backup_timeout` of 2 s.
   - D-034: internal `/stats/near-cache`, which relies on a private client attribute.
   - D-035: the generated client-flow doc.
6. **D-017:** before `sale_opens_at`, reserve gives 404 `SHOWTIME_NOT_FOUND`, not the 409 that design §14 test 8 names, because the ticket-service cannot tell "scheduled" from "unknown" without Postgres.

## Known gaps beyond design §13

- **R-30:** persistence capacity (above).
- **R-29:**
  - A double-applied reservation-state CAS makes the real winner skip its seat effects. Repair handles it after `SETTLE_GRACE_MS`, but no user `reservation.*` event is sent.
  - This path is not unit-tested for the payment-service.
- **R-02:** stale seat maps after a lost invalidation were never observed, so the TTL bound is asserted but unexercised.
- **R-13:** several concurrent requests on one replica refresh the same expired keys at once (26,391 misses against 7,500 for one refresh per replica per 10 s at 50 VUs). Single-flight refresh or chunking would fix it.
- **The seat map is CPU-bound in Python.** That is an inference: 86.73 ms p50 for 500 seats at a 99.6 % hit rate. No profiler was run.
- **Benchmark limits:**
  - one host, with k6 on the same CPUs;
  - one run per mode;
  - Postgres persistence throughput and consumer lag not measured;
  - the near-cache-off seat map showed periodic 158–212 ms requests every 2–2.5 s, cause unknown.
- **Not tested:** the loss of two members, a network partition (split brain), and a Redis outage during a sale. The last is designed to be harmless (events are dropped) but has no test.
- **R-25 / D-030:** heartbeat timeout of 10 s. Long GC pauses could cause false member removal; this was not tested.
