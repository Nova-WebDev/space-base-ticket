# Decisions

Autonomous decisions taken while the owner was away. Each one keeps the no-double-booking invariants (design §6) and the hot-path rules (CLAUDE.md rules 2 to 4) intact. Entries marked **NEEDS-REVIEW** await the owner.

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
