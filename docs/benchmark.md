# Benchmark

Design §15. The scripts and exact commands are in `loadtest/README.md`. The raw output of the runs reported here is in `loadtest/results/final/`:
- k6 JSON summaries and logs;
- near-cache and background-task statistics before and after every scenario;
- consumer-lag series (`*.lag.csv`);
- the per-request CSV of the TTL scenarios;
- the py-spy profile;
- `summary.md`.

These numbers replace the Phase 5 numbers. The Phase 5 runs had a full persistence ringbuffer (R-30) and no single-flight, so they are not comparable; they remain in git history (`e92adaf`).

## Machine and setup

- AMD Ryzen AI 9 HX 370 (12 cores, 24 threads, up to 5.16 GHz), 62 GiB RAM, Fedora, Linux 6.19.10, Docker 29.7.2 (overlayfs).
- Everything runs on this one host: the full `docker-compose.yml` stack **and** the k6 load generator (v2.4.0, in Docker on the compose network).
  - The stack is 3 Hazelcast 5.7.0 members with 1 GiB heap each, 3 ticket-service replicas, payment-service, worker, Postgres 17, Redis, sse-gateway and nginx.
  - No CPU limits are set. k6 competes with the system under test for the same CPUs, so the numbers are a lower bound for a multi-host deployment and are not comparable to one.
- Every request goes through nginx, like a client's. Each ticket-service replica is a single uvicorn process with uvloop and one Hazelcast client.
- Production timings: `HOLD_SECONDS=300`, reaper every 1 s, `NEAR_CACHE_TTL_SECONDS=10`, ringbuffer capacity 440,000 with a 600 s TTL.
- **A fresh cluster per mode** (`docker compose down -v` and `up`), then **3 runs per mode** on that cluster. `bench.sh` checked that all three replicas ran with the intended `NEAR_CACHE_ENABLED`.
- Single-flight seat-map reads (D-042) are active in the near-cache-on mode.

## Results, per run

- `http errors` counts statuses other than the expected ones (200 for reads; 202 or 409 for reserve).
- Latency is the k6 `http_req_duration` of the measured requests. `req/s` = requests ÷ measured window.
- Hits and misses are the change in the `seats` near-cache counters, summed over the three replicas. A miss is a network `get` to a member.
- `dropped` is the change in background tasks dropped at the cap, summed over the replicas (design §5.10).
- The lag columns read: events added to the ringbuffer during the scenario / maximum consumer lag in events / mean lag while k6 ran / seconds from the end of k6 until the lag was 0. The lag is the ringbuffer tail minus the consumer's stored offset, sampled every 0.5 s.

| scenario | mode, run | requests | window s | req/s | p50 ms | p95 ms | p99 ms | max ms | http errors | status counts | hits / misses | dropped | events / max lag / mean lag / drain s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| seat map, 500 seats, 50 VUs | on, r1 | 36854 | 30.1 | 1225.1 | 33.36 | 84.97 | 103.95 | 173.78 | 0.00% | | 3414000 / 6000 | 0 | 0 / 0 / 0 / 0.0 |
| | on, r2 | 35573 | 30.1 | 1182.4 | 34.09 | 90.34 | 107.97 | 156.98 | 0.00% | | 3290000 / 6000 | 0 | 0 / 0 / 0 / 0.0 |
| | on, r3 | 35387 | 30.1 | 1177.5 | 33.71 | 93.17 | 110.43 | 138.82 | 0.00% | | 3221000 / 6000 | 0 | 0 / 0 / 0 / 0.0 |
| | off, r1 | 7517 | 30.3 | 248.2 | 77.10 | 577.24 | 618.74 | 677.23 | 0.00% | | — | 0 | 0 / 0 / 0 / 0.0 |
| | off, r2 | 7460 | 30.3 | 246.2 | 40.09 | 598.86 | 633.59 | 668.76 | 0.00% | | — | 0 | 0 / 0 / 0 / 0.0 |
| | off, r3 | 7548 | 30.2 | 249.5 | 46.50 | 583.72 | 608.81 | 653.47 | 0.00% | | — | 0 | 0 / 0 / 0 / 0.0 |
| reserve, hot 50-seat hall, 1–4 seats, 202s cancelled, 50 VUs | on, r1 | 39289 | 30.1 | 1306.4 | 22.31 | 85.61 | 109.12 | 168.13 | 0.00% | 202=11493, 409=27796 | 0 / 50 | 0 | 22986 / 120 / 31 / 0.0 |
| | on, r2 | 42489 | 30.1 | 1412.5 | 20.41 | 81.90 | 103.40 | 158.18 | 0.00% | 202=12417, 409=30072 | 0 / 50 | 0 | 24834 / 132 / 31 / 0.0 |
| | on, r3 | 41544 | 30.1 | 1382.1 | 20.66 | 81.97 | 103.17 | 161.73 | 0.00% | 202=12077, 409=29467 | 0 / 50 | 0 | 24154 / 151 / 26 / 0.0 |
| | off, r1 | 41361 | 30.0 | 1376.7 | 20.58 | 82.65 | 101.71 | 153.85 | 0.00% | 202=12481, 409=28880 | — | 0 | 24962 / 558 / 57 / 0.0 |
| | off, r2 | 44943 | 30.0 | 1495.7 | 18.89 | 78.94 | 98.10 | 169.68 | 0.00% | 202=13570, 409=31373 | — | 0 | 27140 / 372 / 66 / 0.0 |
| | off, r3 | 45060 | 30.1 | 1498.9 | 18.72 | 77.62 | 97.36 | 154.56 | 0.00% | 202=13566, 409=31494 | — | 0 | 27132 / 310 / 60 / 0.0 |
| reserve, 40 halls, 20000 distinct single seats, 50 VUs | on, r1 | 20000 | 10.7 | 1872.8 | 19.28 | 78.95 | 95.28 | 126.68 | 0.00% | 202=20000 | 0 / 25000 | 0 | 20000 / 10228 / 4995 / 1.5 |
| | on, r2 | 20000 | 10.9 | 1834.4 | 19.82 | 77.09 | 95.55 | 120.44 | 0.00% | 202=20000 | 0 / 25000 | 0 | 20000 / 9356 / 4494 / 1.5 |
| | on, r3 | 20000 | 12.5 | 1598.7 | 23.15 | 86.98 | 116.65 | 256.97 | 0.00% | 202=20000 | 0 / 25000 | 0 | 42092 / 22952 / 10704 / 16.6 |
| | off, r1 | 20000 | 10.0 | 1996.4 | 18.13 | 70.28 | 86.86 | 122.54 | 0.00% | 202=20000 | — | 0 | 20000 / 10205 / 5049 / 1.0 |
| | off, r2 | 20000 | 10.1 | 1975.7 | 16.96 | 74.12 | 89.14 | 137.90 | 0.00% | 202=20000 | — | 0 | 20000 / 10568 / 4969 / 2.0 |
| | off, r3 | 20000 | 11.0 | 1820.7 | 18.61 | 76.74 | 92.70 | 211.35 | 0.00% | 202=20000 | — | 0 | 45281 / 26545 / 10615 / 19.1 |
| seat map, 2500 seats, constant 20 req/s | on, r1 | 901 | 45.0 | 20.0 | 34.02 | 80.49 | 119.00 | 201.30 | 0.00% | | 2215000 / 37500 | 0 | 0 / 0 / 0 / 0.0 |
| | on, r2 | 901 | 45.0 | 20.0 | 33.11 | 80.74 | 116.76 | 189.76 | 0.00% | | 2215000 / 37500 | 0 | 0 / 0 / 0 / 0.0 |
| | on, r3 | 900 | 45.0 | 20.0 | 33.94 | 89.63 | 120.38 | 201.22 | 0.00% | | 2212500 / 37500 | 0 | 0 / 0 / 0 / 0.0 |
| | off, r1 | 901 | 45.0 | 20.0 | 43.37 | 74.75 | 88.74 | 99.49 | 0.00% | | — | 0 | 0 / 0 / 0 / 0.0 |
| | off, r2 | 901 | 45.0 | 20.0 | 42.96 | 72.54 | 85.60 | 100.81 | 0.00% | | — | 0 | 0 / 0 / 0 / 0.0 |
| | off, r3 | 901 | 45.0 | 20.0 | 42.74 | 74.03 | 88.37 | 102.57 | 0.00% | | — | 0 | 0 / 0 / 0 / 0.0 |

Notes:
- The reserve scenarios do not read `seats` through the near cache. Their misses (50; 25000 = 40 × 625) are the seat-map reads in k6 `setup()` that wait for each hall to open.
- `expirations` stays 0 in the client counters even when entries expire; an expired entry counts as a miss on the next `get`.
- **Run 3 of the spread scenario** also carries the expiry events of run 1's 20,000 holds. They were created with `HOLD_SECONDS=300` about 5 minutes earlier, and the reapers expired them during run 3. That accounts for the 42,092 and 45,281 events (20,000 created + about 22,000–25,000 expired), the higher lag and the longer drain.

## Seat-map network calls and the near-cache TTL (design §2, R-13, R-14)

- **500 seats, 50 VUs, near cache on:** 6,000 misses in every run, which is 500 seats × 3 replicas × 4 refreshes (cold at t = 0, then every 10 s across the 5 s warm-up plus the 30 s window). 99.8 % of lookups were hits (3,414,000 / 3,420,000 in r1).
  - Before single-flight (Phase 5) the same scenario showed 26,391 misses: several concurrent requests refreshed the same expired keys.
  - **Between TTL refreshes the seat map made zero network calls.**
- **2500 seats, 20 req/s, near cache on:** 37,500 misses in each run = 2500 × 3 × 5 (cold, then 10, 20, 30 and 40 s). The TTL refresh costs 750 member `get`s per second for one 2500-seat hall, whether or not anything changed (R-14).
- **Cold seat map** (the first read of a new 2500-seat showtime on each replica, near cache on). The first 6 requests per run, in ms:
  - r1: 150.1, 116.2, 31.9, 36.9, 201.3, 84.8
  - r2: 100.8, 173.9, 66.5, 125.9, 41.5, 45.8
  - r3: 128.8, 101.5, 35.9, 106.9, 106.7, 82.2
  The run medians were 33–34 ms.
- **TTL refresh spikes** (near cache on), as requests slower than 3 × median:
  - 15, 17 and 20 per run.
  - The large majority fall within 0.5 s of a TTL boundary (offsets 10.1–10.3, 20.2–20.5, 30.2–30.7 and 40.2–40.9 s), at 103–201 ms.
  - A few fall outside the boundaries, at 101–120 ms (offsets 11.3, 12.8, 14.0, 18.7, 24.8, 35.1, 35.2 and 42.1 s).
- **Near cache off, same load:** every request is one `get_all` of 2500 keys. 0 requests were slower than 3 × median, and the max was 99.49–102.57 ms. The near-cache-off mode therefore had a higher median (42.74–43.37 ms against 33.11–34.02 ms) but a lower p99 (85.60–88.74 ms against 116.76–120.38 ms) and max at this rate, because it has no refresh spikes.

## Postgres consumer lag

- **Hot hall** (22,986–27,140 events per 30 s run, about 760–900 events/s): the maximum lag was 120–151 events with the near cache on and 310–558 with it off. The mean lag was 26–31 and 57–66 events. The lag was 0 at the first sample after k6 ended.
- **Spread** (20,000 events in about 10–11 s, about 1,800–2,000 events/s): the maximum lag was 9,356–10,568 events, and the mean was 4,494–5,049 while load ran. The consumer reached lag 0 1.0–2.0 s after k6 ended.
- **Spread run 3** (with the extra expiry burst): the maximum lag was 22,952 and 26,545 events, and the drain took 16.6 and 19.1 s.
- No background task was dropped in any run (0 at the cap). Outbox retries were not counted. The largest scenario wrote 45,281 events against a capacity of 440,000.

## Profile of one replica during the 500-seat scenario (near cache on)

py-spy (latest from PyPI at run time) in blocking mode, `--idle`, 100 Hz for 30 s, on `cinema-ticket-service-1`, during a separate seat-map run. That run measured 1203.5 req/s overall, p50 33.97 ms and p99 113.70 ms, with profiling overhead on one of the three replicas. Raw stacks: `profile-seatmap.txt`; table: `profile-seatmap.md`.

- 76,875 samples over all threads. The Hazelcast client's and the executor's threads were parked in `Condition.wait`.
- **Event-loop thread:** 2,999 samples. **72.8 % waiting in the loop** (leaf `Runner.run`, uvloop native code), **27.2 % running Python**.
- Where the busy time went (share of the 815 busy samples):

| inclusive % | where |
|---|---|
| 50.3 | the `seat_map` route handler |
| 35.8 | `SeatMapResponse.of`, building the response model (of which pydantic `BaseModel.__init__` self time: 28.3) |
| 23.4 | Hazelcast `Map.get` on near-cache hits (of which `murmur_hash3_x86_32` key hashing in `Data.__hash__`: 16.3; `NearCache.__getitem__`: 18.9 inclusive) |
| 14.2 | `GetSeatMap.execute` (the use case, incl. its `gather`) |
| 5.0 | `TypeAdapter.dump_json` (JSON encoding) |
| about 10 | FastAPI, Starlette and uvicorn request and middleware plumbing outside the handler |

- At this load, the profiled replica's event loop was idle 72.8 % of the time. The 33–34 ms p50 is therefore not explained by that replica's CPU. The numbers do not show where the rest of the latency is spent. k6, nginx and the other containers share the same CPUs; this was not measured.

## What the numbers show

- **Seat map, 500 seats, 50 VUs.** Near cache on: 1177.5–1225.1 req/s, p50 33.36–34.09 ms, p99 103.95–110.43 ms. Near cache off: 246.2–249.5 req/s, p50 40.09–77.10 ms, p99 608.81–633.59 ms. On gives 4.7–4.9 × the throughput and about one sixth of the p99.
- **Reserve throughput does not depend on the near cache.** Hot hall: 1306.4–1412.5 req/s on and 1376.7–1498.9 off. Spread: 1598.7–1872.8 on and 1820.7–1996.4 off. The off mode was higher in every pair. Run-to-run variation within one mode was up to 9 % (hot: 8.1 % on, 8.9 % off) and up to 17 % (spread, which includes the expiry burst of run 3), so the difference is of the same order. The p50 was 16.96–23.15 ms and the p99 86.86–116.65 ms in all 12 reserve runs.
- **0 HTTP errors in all 24 runs.** 20000/20000 reservations were accepted in every contention-free run.
- **Persistence keeps up with these rates.** The worst lag outside the expiry burst was 10,568 events, drained within 2.0 s. The ringbuffer's own size was not sampled, only the lag.
