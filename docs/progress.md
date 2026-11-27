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
