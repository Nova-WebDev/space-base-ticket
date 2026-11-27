# CLAUDE.md — Cinema Ticket Sale (Space-Based)

## Mission

A cinema ticket sale backend built on space-based architecture. During a sale, Hazelcast holds the truth. Postgres is a durable copy that a worker fills asynchronously. The goal of this project is to prove, with tests and benchmark numbers, that a Python/FastAPI service can sell seats with no database I/O on the request path and with zero double booking.

There is no frontend. The HTTP API, the SSE events and the docs are the whole product surface. Docs are deliverables, not an afterthought.

The source of truth for behavior is `docs/design.md`. Work in phases, following `docs/phases.md`.

## Golden rules (non-negotiable)

1. **No comments in code.** None: no inline, block or TODO comments, and no docstrings that explain code. Code must be self-explanatory through naming and structure. Docs go in `docs/`.
2. **Never make a correctness decision from a near-cache read.** Availability, ownership and state transitions are decided only by atomic member-side operations: `replace_if_same`, `put_if_absent`, `remove_if_same`. Near cache is for building the seat map shown to clients, nothing else.
3. **The ticket-service request path never touches Postgres and never awaits Redis or the persistence ringbuffer.** Those calls go to background tasks that are scheduled after the atomic Hazelcast operations succeed.
4. **Never call blocking Hazelcast APIs inside async code.** No `.blocking()` proxies in handlers, use cases or background tasks. Bridge the client's futures to asyncio, or use the client's native asyncio API if the installed version has one (see Phase 0).
5. **CAS uses the exact object that was just read.** Always pass the value returned by `get` as the `old_value` of `replace_if_same` or `remove_if_same`. Never re-serialize it.
6. **No TTL, max-idle or eviction on member-side maps** (`seats`, `reservations`, `showtimes`). Expiry is modeled in the data (`expires_at`) and enforced by CAS, never by Hazelcast TTL.
7. **Never call `get_all` on a near-cached map in ticket-service.** The Python client's near-cache `get_all` does not populate the near cache and raises `ValueError` when any requested key is already near-cached (client bug, `docs/hazelcast-client-notes.md` §7). Build the seat map from per-key `get` calls with `asyncio.gather`. The worker and payment-service have no near cache and may use `get_all` and `put_all`.
8. **Every Hazelcast client uses `default_int_type="LONG"`.** Epoch-millisecond predicate arguments fail to serialize otherwise.
9. **Seat value semantics are fixed:** `"A"` means available, a reservation id means held, `"S"` means sold. A missing seat key means unknown and is treated as unavailable (fail closed).
10. **Stop on contradictions.** If the spec conflicts with the real Hazelcast Python client API, or something in the spec is infeasible, stop and report. Do not improvise a different consistency model.
11. **Work phase by phase.** At the end of each phase, run every test of that phase and of earlier phases, then stop and report: what was built, test results, deviations, open questions.

## Seat keys

Seat key format is `"{showtime_id}:{row}-{col}"` as a plain `str` (design §3.1). The `@` partition-aware format is not used.

## Repository layout

```
ticket-space-base/
  CLAUDE.md
  README.md
  docker-compose.yml
  docker-compose.test.yml
  docs/
  nginx/
  postgres/
  hazelcast/
  sse-gateway/        provided by the owner, do not modify
  ticket-service/
  payment-service/
  worker/
  e2e/
  loadtest/
  scripts/
```

## Service layout (Clean Architecture)

Every Python service follows this shape:

```
<service>/
  Dockerfile
  pyproject.toml | requirements.txt   match sse-gateway's tooling
  app/                shared kernel: settings, hazelcast client bootstrap, redis bootstrap, db (worker only), main.py, exception handler
  <domain>/
    core/
      entities/
      interfaces/
      use_cases/
      errors/
    infrastructure/
      hazelcast/
      redis/
      data/           worker only (Postgres repositories)
  di/
  routers/
  schemas/
  tests/
    unit/
    integration/
```

- `core/` imports nothing from FastAPI, Hazelcast, Redis or SQLAlchemy.
- Interfaces are full, cohesive abstract classes (ABC), one per concern. Do not split them into tiny per-use-case interfaces.
- Errors: a `DomainError` base class with a `status_code` and a stable `code` string on each subclass, plus one global exception handler. Error body: `{"code": "...", "message": "...", "details": {...}}`.
- Time comes from a `Clock` interface. Ids come from an `IdGenerator` interface. Unit tests use fakes for both, so no test ever sleeps to exercise expiry logic.
- Each service owns its own copy of the entities it needs. Services share nothing at the code level. The Hazelcast data contract in `docs/design.md` is the only shared thing.

## Conventions

- Before writing any service, read `sse-gateway/` and copy its conventions: Dockerfile style, settings loading, logging, dependency tooling and Python version.
- Run uvicorn with one worker per container and uvloop. Each process holds exactly one Hazelcast client and therefore one near cache.
- All configuration comes from environment variables, listed in `docs/design.md` §12.
- JSON field names are `snake_case`. Timestamps in the API are ISO-8601 UTC. Timestamps inside Hazelcast are epoch milliseconds (int).
- Money is an integer in the smallest currency unit.

## Commands

- Run everything: `docker compose up -d --build`
- Run unit tests for a service: `docker compose -f docker-compose.test.yml run --rm <service>-unit`
- Run integration and e2e tests: `docker compose -f docker-compose.test.yml up -d --build infra && docker compose -f docker-compose.test.yml run --rm e2e`
- Benchmark: see `loadtest/README.md`

Keep these commands accurate in `README.md` whenever they change.

## Docs Claude Code must produce and keep current

- `docs/sse-contract.md`: how sse-gateway consumes Redis messages, plus every event this system publishes
- `docs/hazelcast-client-notes.md`: the verified Hazelcast Python client API facts the code relies on
- `docs/api.md`: every endpoint, with request/response examples, every error code and a curl example
- `docs/client-flow.md`: a step-by-step walkthrough of a full purchase using only curl and an SSE listener, including the failure paths
- `docs/auth.md`: the current no-auth assumption and the plan to add auth later
- `docs/benchmark.md`: method, machine, raw numbers, conclusions
- `docs/design.md`: update it only when the owner approves a deviation
- `docs/decisions.md`: every autonomous decision, with context, options, choice, reason and the marker NEEDS-REVIEW
- `docs/progress.md`: per phase, what was built, test counts and results, the commit hash
- `docs/risks.md`: every risk, limitation, client bug, unverified assumption and untested scenario, with severity, impact and mitigation
- `docs/REPORT.md`: the final report for the owner

## Autonomous mode (approved by the owner)

All phases run without stopping for approval. One git commit per phase. Contradictions or unclear points do not stop work: choose the option that keeps design §6 and rules 2 to 4 intact, implement it, and record it in `docs/decisions.md` with NEEDS-REVIEW. Never weaken an assertion, raise a timeout to hide a race, or skip a test. To resume after a context reset, read `CLAUDE.md`, `docs/design.md`, `docs/decisions.md` and `docs/progress.md`.
