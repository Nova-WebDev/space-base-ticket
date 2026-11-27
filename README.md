# Cinema ticket sale (space-based)

A cinema ticket sale backend in which Hazelcast holds the truth during a sale and Postgres is a durable copy filled asynchronously. See `docs/design.md`.

## Run

```
./scripts/gen-dev-keys.sh
docker compose up -d --build --wait
./scripts/cluster-status.sh
```

nginx listens on `http://localhost:8080`.

## Test

```
docker compose -f docker-compose.test.yml run --rm --build ticket-service-unit
docker compose -f docker-compose.test.yml run --rm --build payment-service-unit
docker compose -f docker-compose.test.yml run --rm --build worker-unit

docker compose -f docker-compose.test.yml up -d --build infra
docker compose -f docker-compose.test.yml run --rm --build ticket-service-integration
docker compose -f docker-compose.test.yml run --rm --build payment-service-integration
docker compose -f docker-compose.test.yml run --rm --build worker-integration
docker compose -f docker-compose.test.yml run --rm --build e2e
docker compose -f docker-compose.test.yml down -v
```

## Docs

- `docs/design.md`: source of truth
- `docs/hazelcast-client-notes.md`: verified Hazelcast client facts
- `docs/sse-contract.md`: SSE gateway contract and event mapping
- `docs/auth.md`: identity today and the plan
- `docs/decisions.md`, `docs/risks.md`, `docs/progress.md`
