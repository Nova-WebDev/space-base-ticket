# Final report

Phases 0–6 are done and committed, one commit per phase (`git log`). Phase 6 implemented the owner's decisions on the Phase 5 report. This report summarizes what the tests and the benchmark show, what still needs a decision, and what remains unverified.

## Reading order

1. This report.
2. [`docs/design.md`](design.md): updated with the Phase 6 decisions (§3.3, §3.4, §3.6, §4, §5.3, §5.8, §5.9, §5.10, §8, §9, §11, §12, §14).
3. [`docs/decisions.md`](decisions.md): 46 decisions. D-036 to D-046 are the Phase 6 interpretations; read D-036, D-037, D-040 and D-042 first.
4. [`docs/risks.md`](risks.md): R-32, R-30, R-29, R-31, R-33, R-35 first. R-17 and R-18 are closed.
5. [`docs/benchmark.md`](benchmark.md): 24 runs, consumer lag and the py-spy profile.
6. [`docs/client-flow.md`](client-flow.md): the product as a client sees it, regenerated from the running stack. Section 6 covers the new payment paths.
7. [`docs/api.md`](api.md), [`docs/sse-contract.md`](sse-contract.md), [`docs/hazelcast-client-notes.md`](hazelcast-client-notes.md), [`docs/auth.md`](auth.md), [`docs/progress.md`](progress.md).

## What Phase 6 changed (owner decisions)

| Item | Result |
|---|---|
| 1. R-30 ringbuffer | TTL 600 s, capacity **440,000**. Sized from measurement: mean event 422.1 B, 485–495 B of heap per stored item, ≤ 25 % of the 1 GiB heap (worst case 24.6 %, average 20.3 %). Maximum sustained rate **733 events/s**. Background tasks are capped per process (drop new work, count it). Fill-to-capacity test: reserve 2.2 ms median and 12.5 ms max in the final run; pending tasks never above the cap; stuck tasks keep retrying. |
| 2. R-18 | `PAYMENT_NOT_STARTED` removed. `complete` on `held` sells it; on a due `held`, it expires it and records a refund. |
| 3. R-17 | Payments keyed by `payment_ref`: a `payments` list on the entry, migration `0002`, and the consumer upserts per ref. A second ref after a refund gets its own refund row and its own `payment_failed` (unit and e2e tests). |
| 4. R-29 | A `False` acquire is re-checked with `replace_if_same(key, rid, rid)`; a `False` reservation CAS is re-checked by exact stored bytes. Unit-tested in both services, with real-cluster adapter tests. The identical-bytes double win is verified: duplicate user events and persistence events, while seat effects stay exactly-once (R-31). No locking. |
| 5. R-13 | Single-flight per showtime per replica. 500-seat seat map: 1177.5–1225.1 req/s (Phase 5: 352.3), misses exactly one refresh per replica per 10 s. py-spy profile recorded. |
| 6. Redis outage | e2e: 10 of 10 purchases succeeded with Redis killed (slowest 16–17 ms), no SSE delivered, SSE recovered after Redis returned. |
| 7. Benchmark | A fresh cluster per mode, 3 runs per mode, consumer lag sampled every 0.5 s. `docs/benchmark.md` replaced. |

## Test totals (final run, fresh test stack)

| Suite | Result |
|---|---|
| `ticket-service-unit` | 89 passed |
| `payment-service-unit` | 44 passed |
| `worker-unit` | 66 passed |
| `ticket-service-integration` | 15 passed |
| `payment-service-integration` | 4 passed |
| `worker-integration` | 13 passed |
| `e2e` (including chaos test 11 and the Redis outage) | 24 passed, 3 consecutive runs |

Total: 255 tests per full run. Nothing was skipped, and no assertion was weakened. Four tests encoded behaviour that the owner decisions changed, so they were replaced or split, as listed in `docs/progress.md`.

## Benchmark summary

One host (Ryzen AI 9 HX 370, 24 threads, 62 GiB RAM) runs the whole stack and k6. Three runs per mode; ranges below are over those runs.

| Scenario | Near cache on | Near cache off |
|---|---|---|
| Seat map, 500 seats, 50 VUs | 1177.5–1225.1 req/s, p50 33.36–34.09, p99 103.95–110.43 ms | 246.2–249.5 req/s, p50 40.09–77.10, p99 608.81–633.59 ms |
| Seat map, 2500 seats, 20 req/s | p50 33.11–34.02, p99 116.76–120.38, max 189.76–201.30 ms | p50 42.74–43.37, p99 85.60–88.74, max 99.49–102.57 ms |
| Reserve, hot hall | 1306.4–1412.5 req/s, p99 103.17–109.12 ms | 1376.7–1498.9 req/s, p99 97.36–101.71 ms |
| Reserve, 40 halls | 1598.7–1872.8 req/s, p99 95.28–116.65 ms | 1820.7–1996.4 req/s, p99 86.86–92.70 ms |

- 0 HTTP errors in 24 runs; 0 background tasks dropped.
- **Consumer lag:**
  - hot hall: max 120–558 events, lag 0 at the first sample after load ended;
  - spread: max 9,356–10,568 events, drained in 1.0–2.0 s;
  - spread run 3, which also carried the expiry of run 1's holds: max 22,952 and 26,545 events, drained in 16.6 and 19.1 s.
- **TTL cost:**
  - cold 2500-seat reads took 31.9–201.3 ms;
  - each 10 s boundary showed requests of 103–201 ms;
  - the refresh costs 750 member `get`s per second for one 2500-seat hall;
  - at 20 req/s the near-cache-off mode had a lower p99, because it has no refresh spikes.
- **Profile:**
  - **(a) The replica was mostly idle.** At about 400 req/s per replica, the event-loop thread waited 72.8 % of the time.
  - **(b) Where the busy time went:**
    - 35.8 % building the response model (28.3 % self time in pydantic `BaseModel.__init__`);
    - 23.4 % in Hazelcast `Map.get` on near-cache hits (16.3 % in `murmur_hash3_x86_32` key hashing);
    - 14.2 % in the use case;
    - 5.0 % in JSON encoding.
  - **(c) The latency is not explained by that replica's CPU.** Where the rest of the 33–34 ms p50 goes is not measured.

## Open decisions for the owner

1. **R-32: the background-task cap drops SSE along with persistence (D-040).** With a full ringbuffer, the stuck persistence tasks fill the cap, and SSE for new transitions is dropped even though Redis is healthy. A reservation whose last transition was dropped stays stale in Postgres. Options:
   - separate caps for persistence and SSE;
   - a persistence-only cap, letting SSE run uncapped (SSE tasks finish in milliseconds);
   - alerting on `dropped > 0`.
2. **R-31: duplicate user events from identical bytes.** Accepted by the owner. Clients must dedupe on `(event, meta.version)`; `docs/client-flow.md` rule 4 says so. If that is not acceptable, the actor id would have to be part of the entry, which changes the data contract.
3. **R-35: the `payments` list is unbounded.** Every new ref is recorded by rule, so a client can grow one entry without limit. Proposed: rate-limit `/complete` at nginx.
4. **D-037: global `payment_ref` uniqueness is checked only in Postgres** (as a violation). Enforcing it in the space would need a new `payments` map with `put_if_absent`, which changes the data contract and adds one round trip per payment.
5. **Seat-map CPU options (R-13; profile above). Not implemented, as instructed:**
   - serialize the response without pydantic models (`SeatMapResponse.of` plus `BaseModel.__init__` is 35.8 % of the busy time);
   - cache the serialized response per showtime for the near cache's lifetime, invalidated by `seats.*` changes (risky: it is a second cache);
   - pre-compute the `Data` keys of a showtime once (key hashing in `murmur_hash3_x86_32` is 16.3 %; it needs client internals);
   - chunk the cold `gather` for very large halls.
   The profile shows the replica idle 72.8 % of the time at this load, so none of these is needed for the measured throughput.
6. **R-29 residue.** The production-stack member-kill burst that measured 39 of 900 false 409s before the fix was **not re-run** after it. A re-run would quantify the remaining false-409 rate.
7. **Every NEEDS-REVIEW decision in `docs/decisions.md`** (D-001 to D-046; D-020 is superseded).

## Known gaps beyond design §13

- **R-33: a stale negative near-cache entry (404 for a new showtime) on one replica after a member rejoin**, observed once. Not reproduced in 162 probes since then (45 in 1 kill/rejoin run, 60 in 3 chaos-plus-probe runs, 57 in 5 full e2e runs; all ≤ 0.12 s). It fails closed and is bounded by the TTL; chaos test 11 now asserts the bound. The mechanism is not confirmed, because the client's own logs are not emitted.
- **D-038: no rolling upgrade.** Entries written before Phase 6 (with `payment`) are not migrated. Deploy between sales.
- **Sustained sale rate.** At 733 events/s, persistence lags beyond about 250–370 reservations/s sustained. The request path is unaffected; Postgres and `reservation.confirmed` lag. Not tested at that rate for longer than 30 s.
- **Benchmark limits:**
  - one host, with k6 on the same CPUs;
  - 3 runs per mode, run-to-run variation up to 17 %;
  - the ringbuffer size itself was not sampled, only the lag;
  - outbox retries were not counted;
  - profiling was done on one replica in a separate run.
- **Still untested:** the loss of two members, a network partition (split brain), and long GC pauses against the 10 s heartbeat timeout (R-27).
