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
