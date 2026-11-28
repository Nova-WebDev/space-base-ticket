# Benchmark

Design §15. Scripts and exact commands: `loadtest/README.md`. Raw output of the run reported here: `loadtest/results/final/` (k6 JSON summaries, k6 logs, near-cache statistics before and after every scenario, per-request CSV of the TTL scenario, `summary.md`).

## Machine and setup

- AMD Ryzen AI 9 HX 370 (12 cores, 24 threads, up to 5.16 GHz), 62 GiB RAM, Fedora, Linux 6.19.10, Docker 29.7.2 (overlayfs).
- Everything runs on this one host: the full `docker-compose.yml` stack (3 Hazelcast 5.7.0 members with 1 GiB heap each, 3 ticket-service replicas, payment-service, worker, Postgres 17, Redis, sse-gateway, nginx) **and** the k6 load generator (v2.4.0, in Docker on the compose network). No CPU limits are set. k6 competes with the system under test for the same CPUs, so the numbers are a lower bound for a multi-host deployment and are not comparable to one.
- Every request goes through nginx, like a client's.
- Production timings (`HOLD_SECONDS=300`, reaper every 1 s, `NEAR_CACHE_TTL_SECONDS=10`). Each ticket-service replica is a single uvicorn process with uvloop and one Hazelcast client.
- `loadtest/bench.sh` ran each mode on freshly recreated ticket-service replicas (empty near caches). It checked that all three replicas ran with the intended `NEAR_CACHE_ENABLED`.
- **One run per mode.** The only same-mode repeat is the near-cache-on half of the discarded first run (see the end of this document), which ran with the near cache really on. Same mode, two runs: seat map 360.8 / 352.3 req/s, p50 68.26 / 86.73 ms, p99 431.81 / 493.28 ms; hot hall 1475.8 / 1320.7 req/s; spread 1910.8 / 1876.2 req/s; TTL p50 33.22 / 34.18 ms. Run-to-run variation is therefore up to about 11 % in throughput and 27 % in p50.

## Persistence was saturated during the reported run (R-30)

Both benchmark runs used the same Hazelcast cluster. Together they wrote more than the 200,000 items the `persistence-events` ringbuffer holds for its 1 h TTL (capacity 200000, overflow `FAIL`). After the runs the ringbuffer was full (head 0, tail 199999), and 25,942 reservations were stuck `held` in Postgres. The exact moment it filled was not recorded. The first (discarded) run alone created about 130,000 reservations, so the ringbuffer was most likely full for most or all of the reported run. In that state every background `add` fails and is retried with backoff. The request-path numbers below therefore include that retry load, not a working persistence path. Postgres throughput and lag were not measured.

## Results

`http errors` counts statuses other than the expected ones (200 for reads; 202 or 409 for reserve). Latency is the k6 `http_req_duration` of the measured requests only. `req/s` = requests ÷ measured window. The near-cache columns are the change in the `seats` near-cache counters summed over the three replicas, from `GET /stats/near-cache`. A miss is a network `get` to a member.

| scenario | near cache | requests | window s | req/s | p50 ms | p95 ms | p99 ms | max ms | http errors | status counts | seats near-cache delta |
|---|---|---|---|---|---|---|---|---|---|---|---|
| seat map, 500 seats, 50 VUs | on | 10631 | 30.2 | 352.3 | 86.73 | 368.88 | 493.28 | 725.64 | 0.00% | | hits=6218609, misses=26391 |
| seat map, 500 seats, 50 VUs | off | 7559 | 30.2 | 249.9 | 50.90 | 579.31 | 617.38 | 655.18 | 0.00% | | (no near cache) |
| reserve, hot hall (50 seats, 1–4 seats each, 202s cancelled), 50 VUs | on | 39698 | 30.1 | 1320.7 | 22.99 | 80.81 | 109.94 | 212.07 | 0.00% | 202=11533, 409=28165 | hits=0, misses=50 |
| reserve, hot hall | off | 41267 | 30.1 | 1372.2 | 20.25 | 82.21 | 107.94 | 249.10 | 0.00% | 202=12420, 409=28847 | (no near cache) |
| reserve, 40 halls, 20000 distinct single seats, 50 VUs | on | 20000 | 10.7 | 1876.2 | 20.24 | 75.28 | 91.13 | 116.73 | 0.00% | 202=20000 | hits=0, misses=25000 |
| reserve, 40 halls | off | 20000 | 11.0 | 1811.8 | 20.24 | 77.74 | 97.41 | 173.88 | 0.00% | 202=20000 | (no near cache) |
| seat map, 2500 seats, constant 20 req/s | on | 901 | 45.1 | 20.0 | 34.18 | 83.97 | 115.80 | 181.56 | 0.00% | | hits=2215000, misses=37500 |
| seat map, 2500 seats, constant 20 req/s | off | 901 | 45.0 | 20.0 | 47.58 | 166.79 | 185.85 | 211.70 | 0.00% | | (no near cache) |

Notes on the counters:
- The reserve scenarios do not read `seats` through the near cache. Their `misses` (50, and 25000 = 40 × 625) are the seat-map reads in k6 `setup()` that wait for each hall to open. Reserve touches the near cache only for `showtimes.get`.
- The hot-hall 202 count includes the immediate cancel of every 202 (the `DELETE` latency is not in the table; it is in `reserve_hot-*.json` as `http_req_duration{name:cancel}`).
- `expirations` stayed 0 in every run, although entries did expire. The client counts an expired entry as a miss on the next `get`.

## Seat-map network calls (design §2)

- Constant-rate 2500-seat map, near cache on: 2,215,000 hits and 37,500 misses = 98.3 % of seat lookups served in-process. 37,500 = 2500 seats × 3 replicas × 5. That is exactly one full refresh per replica at t = 0 (cold), 10, 20, 30 and 40 s. **Between TTL refreshes the seat map made zero network calls. Every 10 s each replica re-read every seat once.**
- Closed-model 500-seat map with 50 concurrent VUs, near cache on: 6,218,609 hits and 26,391 misses (99.6 %). With 50 requests in flight, several requests on the same replica can miss the same expired keys at once. 26,391 is about 3.5 × the 7,500 of one refresh per replica per 10 s over the 5 s warm-up plus 30 s window. The duplicate refreshes were not measured separately.

## Near-cache TTL cost (R-13, R-14)

From `ttl-nc-true.csv` (2500 seats, about 6.7 req/s per replica, median 34.18 ms):

- **Cold seat map** (the first read of a new showtime on each replica, all 2500 keys missing): the first 6 requests took 107.3, 178.2, 64.0, 44.2, 181.6 and 68.8 ms. The 3 slowest of the run's first second were 107, 178 and 182 ms.
- **Expiry spikes:** every request slower than 3 × median fell at a TTL boundary: offsets 10.2–10.3 s (118, 112, 118 ms), 20.4–20.5 s (115, 132, 124 ms), 30.6–30.7 s (111, 160, 128 ms) and 40.7–40.8 s (139, 116, 105 ms). That is 3 slow requests per boundary, one per replica. The per-second maximum was 68–101 ms away from the boundaries and 118–160 ms at them.
- **Background load from the TTL:** 2500 seats × 3 replicas every 10 s = 750 member `get`s per second for this one showtime, whether or not anything changed (R-14).

Near cache off, same load (`ttl-nc-false.csv`, median 47.58 ms): every request is one `get_all` of 2500 keys. 57 requests were slower than 3 × median (158–212 ms), spread over the whole run at about 2–2.5 s intervals, not tied to the TTL. This run does not show their cause.

## What the numbers show

- Seat map, 500 seats, 50 VUs: near cache on gave 352.3 req/s against 249.9 req/s off (+41 %), p95 368.88 ms against 579.31 ms, and p99 493.28 ms against 617.38 ms. The p50 was lower with it off (50.90 ms against 86.73 ms; the earlier near-cache-on run had 68.26 ms). The numbers do not show why.
- Seat map, 2500 seats, 20 req/s: p50 34.18 ms on against 47.58 ms off, and p95 83.97 ms against 166.79 ms.
- Reserve throughput and latency do not depend on the near cache: 1320.7 against 1372.2 req/s on the hot hall, and 1876.2 against 1811.8 req/s spread. The p50 is 20–23 ms and the p99 is 91–110 ms in all four runs. The on/off differences (−3.8 % and +3.6 %) are smaller than the 11 % difference between two runs of the same mode (1475.8 against 1320.7 req/s on the hot hall).
- 0 HTTP errors in all 8 runs. No reservation was rejected in the contention-free scenario (20000/20000 accepted in both modes).
- The seat map is CPU-bound in the ticket-service process, not network-bound. With 98–99.6 % of lookups served from memory, a 500-seat map still costs 86.73 ms p50 at 352 req/s across 3 single-process replicas. Building per-key futures and the 500-element response in Python dominates. This is an inference from the hit ratio; no profiler was run.

## Invalid earlier run (kept for transparency)

The first run of `bench.sh` was discarded. Its "near cache off" half ran with the near cache **on**: a second `docker compose up` recreated the replicas with the default setting. The near-cache counters showed 6.3 M hits in the "off" run, which exposed the bug. The script now passes the setting to both commands and aborts if any replica reports a different `NEAR_CACHE_ENABLED`. All numbers above come from the corrected run.
