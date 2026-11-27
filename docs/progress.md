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

Commit: see `git log` (Phase 0).
