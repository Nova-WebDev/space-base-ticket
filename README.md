# Cinema ticket sale (space-based)

A cinema ticket sale backend built on space-based architecture. During a sale, a 3-member Hazelcast cluster holds the truth. Postgres is a durable copy that a worker fills asynchronously from a ringbuffer. The ticket-service request path never touches Postgres and never awaits Redis or the ringbuffer. Every seat changes only through an atomic compare-and-set on its owning partition, which is what rules out double booking.

There is no frontend. The HTTP API, the SSE events and the docs are the product. The source of truth for behaviour is [`docs/design.md`](docs/design.md). The final report is [`docs/REPORT.md`](docs/REPORT.md).

## Architecture

```mermaid
flowchart LR
  client([client: curl / app])
  subgraph edge
    nginx[nginx :8080]
  end
  subgraph services
    ts1[ticket-service 1]
    ts2[ticket-service 2]
    ts3[ticket-service 3]
    pay[payment-service]
    worker[worker<br/>admin API, loader,<br/>persistence consumer]
    sse[sse-gateway]
  end
  subgraph space[Hazelcast space]
    hz1[(hz1)]
    hz2[(hz2)]
    hz3[(hz3)]
  end
  redis[(redis pub/sub)]
  pg[(postgres)]

  client -->|/api/tickets| nginx
  client -->|/api/payments| nginx
  client -->|/api/admin| nginx
  client -->|/sse| nginx
  nginx --> ts1 & ts2 & ts3
  nginx --> pay
  nginx --> worker
  nginx --> sse
  ts1 & ts2 & ts3 -->|CAS on seats, reservations<br/>near cache for the seat map| space
  pay -->|CAS on reservations, seats| space
  ts1 & ts2 & ts3 -.->|background: ringbuffer add| space
  pay -.->|background: ringbuffer add| space
  ts1 & ts2 & ts3 -.->|background: publish| redis
  pay -.->|background: publish| redis
  worker -->|load seats, read ringbuffer| space
  worker -->|showtimes, persisted events| pg
  redis --> sse
```

Solid arrows are on the request path. Dotted arrows are background tasks scheduled after the atomic Hazelcast operations succeed.

## Run

```sh
./scripts/gen-dev-keys.sh
docker compose up -d --build --wait
./scripts/cluster-status.sh
```

nginx listens on `http://localhost:8080`. Walk through a purchase with [`docs/client-flow.md`](docs/client-flow.md). For short holds, start with `HOLD_SECONDS=20 PAYMENT_EXTENSION_SECONDS=10 docker compose up -d --build --wait`.

## Test

Unit tests need no infrastructure:

```sh
docker compose -f docker-compose.test.yml run --rm --build ticket-service-unit
docker compose -f docker-compose.test.yml run --rm --build payment-service-unit
docker compose -f docker-compose.test.yml run --rm --build worker-unit
```

Integration and e2e tests run against a separate test stack (project `cinema-test`, a real 3-member cluster, `HOLD_SECONDS=3`). e2e includes the chaos test, which kills a member through the Docker socket, and a Redis outage test, which kills Redis during sales. Integration includes a full-ringbuffer test.

```sh
docker compose -f docker-compose.test.yml up -d --build infra
docker compose -f docker-compose.test.yml run --rm --build ticket-service-integration
docker compose -f docker-compose.test.yml run --rm --build payment-service-integration
docker compose -f docker-compose.test.yml run --rm --build worker-integration
docker compose -f docker-compose.test.yml run --rm --build e2e
docker compose -f docker-compose.test.yml down -v
```

Run only the chaos test: `docker compose -f docker-compose.test.yml run --rm e2e pytest -q -s tests/test_05_chaos.py`.

## Benchmark

```sh
docker compose -f docker-compose.test.yml down -v
docker compose up -d --build --wait
./loadtest/bench.sh
```

`bench.sh` recreates the stack for each near-cache mode and runs every scenario 3 times, sampling the Postgres consumer lag. `./loadtest/profile.sh` profiles one replica with py-spy during the seat-map scenario. See [`loadtest/README.md`](loadtest/README.md) for the scenarios and options, and [`docs/benchmark.md`](docs/benchmark.md) for the results.

## Regenerate the client walkthrough

```sh
HOLD_SECONDS=20 PAYMENT_EXTENSION_SECONDS=10 docker compose up -d --build --wait
./scripts/capture-client-flow.sh
```

## Docs

| Doc | What it holds |
|---|---|
| [`docs/REPORT.md`](docs/REPORT.md) | Final report: results, open decisions, reading order |
| [`docs/design.md`](docs/design.md) | Source of truth: data contract, algorithms, invariants |
| [`docs/api.md`](docs/api.md) | Every endpoint and error code, with captured responses |
| [`docs/client-flow.md`](docs/client-flow.md) | A full purchase with curl and SSE, including the failure paths (captured) |
| [`docs/sse-contract.md`](docs/sse-contract.md) | How sse-gateway consumes Redis, plus every event this system publishes |
| [`docs/auth.md`](docs/auth.md) | The no-auth assumption today and the plan |
| [`docs/hazelcast-client-notes.md`](docs/hazelcast-client-notes.md) | Verified Hazelcast Python client facts the code relies on |
| [`docs/benchmark.md`](docs/benchmark.md) | Benchmark method, machine and raw numbers |
| [`docs/decisions.md`](docs/decisions.md) | Every autonomous decision (NEEDS-REVIEW) |
| [`docs/risks.md`](docs/risks.md) | Risks, limitations, client bugs, untested scenarios |
| [`docs/progress.md`](docs/progress.md) | Per-phase progress, test counts, commits |
| [`docs/phases.md`](docs/phases.md) | The phase plan |
