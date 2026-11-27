# HTTP API

Base URL: `http://localhost:8080` (nginx). All bodies are JSON with `snake_case` fields. API timestamps are ISO-8601 UTC with milliseconds (`2030-12-01T14:30:00.000Z`). Money is an integer in the smallest currency unit.

Every error has the same shape:

```json
{"code": "STABLE_CODE", "message": "human readable", "details": {}}
```

Every response from a Python service carries `X-Service` and `X-Instance` headers (decision D-006).

Every example below is a real response captured through nginx from the running stack (`docker compose up`). Only the `Date`, `Server`, `Connection` and `X-Instance` headers were removed.

---

## Admin (worker): `/api/admin`

There is no authentication today (see `docs/auth.md`).

### POST `/api/admin/showtimes`

Creates a showtime in Postgres with status `scheduled`. The loader opens the sale in Hazelcast once `sale_opens_at` passes.

Validation:
- `title` and `hall`: non-empty strings, at most 200 characters
- `rows` and `cols`: integers from 1 to 50 (JSON integers only, so `"10"` is rejected)
- `price`: integer > 0
- `sale_opens_at`: timezone-aware ISO-8601 timestamp
- unknown fields are rejected

```
curl -s -X POST localhost:8080/api/admin/showtimes -H 'content-type: application/json' \
  -d '{"title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-01T18:00:00+03:30"}'
```

**201 Created**
```json
{"id":"01a21c62-c460-709b-a853-d82607de6afa","title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-01T14:30:00.000Z","status":"scheduled","created_at":"2026-11-27T09:42:44.576Z","updated_at":"2026-11-27T09:42:44.576Z"}
```

**400 INVALID_SHOWTIME**, value out of range:
```json
{"code":"INVALID_SHOWTIME","message":"rows must be an integer from 1 to 50","details":{"field":"rows"}}
```

**400 INVALID_SHOWTIME**, timestamp without a timezone:
```json
{"code":"INVALID_SHOWTIME","message":"sale_opens_at must be a timezone-aware timestamp","details":{"field":"sale_opens_at"}}
```

**400 INVALID_SHOWTIME**, wrong type, missing field or malformed JSON:
```json
{"code":"INVALID_SHOWTIME","message":"showtime is invalid","details":{"errors":[{"location":["body","rows"],"message":"Input should be a valid integer"}]}}
```

### GET `/api/admin/showtimes/{id}`

Returns the Postgres row plus `hazelcast_status`: the status of the entry in the space (`"loading"`, `"open"`), or `null` if the sale has not been loaded.

```
curl -s localhost:8080/api/admin/showtimes/01a21c62-c460-709b-a853-d82607de6afa
```

**200 OK**, not yet on sale:
```json
{"id":"01a21c62-c460-709b-a853-d82607de6afa","title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-01T14:30:00.000Z","status":"scheduled","created_at":"2026-11-27T09:42:44.576Z","updated_at":"2026-11-27T09:42:44.576Z","hazelcast_status":null}
```

**200 OK**, after the sale opened:
```json
{"id":"01a21c62-c4d2-763b-8d06-afee4f7a84a2","title":"Arrival","hall":"Hall 2","rows":5,"cols":8,"price":900000,"sale_opens_at":"2026-11-27T09:42:45.000Z","status":"open","created_at":"2026-11-27T09:42:44.690Z","updated_at":"2026-11-27T09:42:45.952Z","hazelcast_status":"open"}
```

**404 SHOWTIME_NOT_FOUND** (also for ids that are not UUIDs):
```json
{"code":"SHOWTIME_NOT_FOUND","message":"showtime not found","details":{"showtime_id":"0193a1c2-0000-7000-8000-000000000000"}}
```

### PATCH `/api/admin/showtimes/{id}`

Moves `sale_opens_at`. This is allowed only while the status is `scheduled`.

```
curl -s -X PATCH localhost:8080/api/admin/showtimes/01a21c62-c460-709b-a853-d82607de6afa \
  -H 'content-type: application/json' -d '{"sale_opens_at":"2030-12-02T18:00:00Z"}'
```

**200 OK**
```json
{"id":"01a21c62-c460-709b-a853-d82607de6afa","title":"Dune: Part Two","hall":"Hall 1","rows":10,"cols":12,"price":1500000,"sale_opens_at":"2030-12-02T18:00:00.000Z","status":"scheduled","created_at":"2026-11-27T09:42:44.576Z","updated_at":"2026-11-27T09:42:44.651Z"}
```

**409 SHOWTIME_ALREADY_LOADING**
```json
{"code":"SHOWTIME_ALREADY_LOADING","message":"showtime sale is already loading or open","details":{"showtime_id":"01a21c62-c4d2-763b-8d06-afee4f7a84a2","status":"open"}}
```

**404 SHOWTIME_NOT_FOUND** has the same shape as for GET. **400 INVALID_SHOWTIME** is returned for a naive or malformed `sale_opens_at`.
