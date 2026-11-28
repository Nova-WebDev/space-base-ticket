# Authentication and authorization

## Today: unverified `X-User-Id`

Every user route of ticket-service and payment-service reads the caller's identity from the `X-User-Id` request header. Nothing verifies it. A missing or empty header returns `401 USER_REQUIRED`. Admin routes (`/api/admin`) have no authentication at all.

The SSE gateway is different: it is owner-provided and already verifies an EdDSA JWT sent in the `access_token` cookie (`docs/sse-contract.md` §2). It routes user-targeted events by the token's `sub`.

**Rule today:** a client must send the same identity twice. It sends `X-User-Id: <id>` to the API and an `access_token` whose `sub` is `<id>` to `/sse`. If they differ, the client never receives its own `reservation.*` events.

### Development keys

The repository contains no private key. For development and tests:

```
./scripts/gen-dev-keys.sh          # writes .dev-keys/private_key.pem and .dev-keys/public_key.pem (gitignored)
./scripts/mint-dev-token.sh alice  # prints a JWT with sub=alice, aud=cinema, exp=now+3600
```

`docker-compose.yml` and `docker-compose.test.yml` mount `.dev-keys/public_key.pem` into sse-gateway at `/keys/public_key.pem` and set `PUBLIC_KEY_PATH=/keys/public_key.pem` and `JWT_AUDIENCE=cinema`. `sse-gateway/` itself is not modified. The e2e runner mounts the private key and mints its own tokens (`e2e/support/tokens.py`). Run `gen-dev-keys.sh` before the first `docker compose up`, otherwise Docker creates an empty directory in place of the missing key file and sse-gateway fails to start.

## Why this is unsafe in production

- **Anyone can be anyone.** Any client can send `X-User-Id: someone-else`. It can then read, cancel and pay for someone else's reservation, because ownership checks compare against a value the caller chose.
- **Bots are free.** Without an identity cost, one client can hold seats under unlimited invented user ids (design §13 already lists the missing per-user limit).
- **Admin is open.** Anyone who reaches nginx can create showtimes and move sale times.
- **Two identities can drift.** The API identity and the SSE identity are only equal by convention.

## The plan

1. **Verify once, at the edge.** nginx, or a small auth gateway in front of it, verifies the same EdDSA JWT the SSE gateway already accepts. It checks the signature, `aud`, `exp` and the revocation key `auth:revoked:{sub}` in Redis, using the same semantics as `sse-gateway/auth/`. A request without a valid token is rejected with 401 before it reaches a service.
2. **Derive the identity from the token.** The edge sets `X-User-Id` from the verified `sub`. That is the only source of the header.
3. **Reject client-supplied identity.** The edge strips any incoming `X-User-Id` before setting its own (`proxy_set_header X-User-Id $jwt_sub`), so a forged header never reaches a service. Services only accept traffic from the internal network.
4. **Carry permissions in the token.** Grants such as `"perms": ["tickets:buy", "admin:showtimes"]` travel inside the JWT. The edge, or one dependency in each service, checks them from the verified claims, so no request needs a database or Redis lookup for authorization. This keeps rule 3 of `CLAUDE.md` intact: no I/O on the ticket-service hot path. Revocation is the one lookup, and it already happens in the gateway path.
5. **Admin routes** require an `admin:*` grant.

## Where it plugs into each service

Each service resolves the caller in **one FastAPI dependency in `di/`** (`current_user_id`), which today reads `X-User-Id` and raises `UserRequired`. Moving to JWTs changes only that dependency:

- **edge verification (preferred):** the dependency keeps reading `X-User-Id`, now trusted because the edge set it, and additionally reads a forwarded permissions header.
- **in-service verification (alternative):** the dependency verifies the token itself with the public key, as `sse-gateway/auth/jwt_decoder.py` does, and returns `sub` and the permissions.

`core/` does not change. Use cases already receive a plain `user_id: str` and compare it with the reservation owner. They never see headers or tokens.

## Payment completion in production: the gateway callback (owner decision, Phase 7)

`POST /api/payments/reservations/{id}/complete` means "the gateway says the money was taken". Today any client can call it with any `payment_ref`, because the gateway is simulated. **In production it must not be callable by clients.** It is the payment gateway's server-to-server callback:

1. **Only the gateway calls it.** nginx does not expose `/complete` to the public. The gateway reaches it through a separate internal or allow-listed route.
2. **Every callback is signed.** The gateway signs the request body (`reservation_id`, `payment_ref`, amount, timestamp) with its key, for example HMAC-SHA256 with a shared secret or the gateway's asymmetric signature scheme. The edge or the payment-service dependency verifies the signature and the timestamp window before the use case runs, and rejects anything unsigned or stale with 401. No database lookup is needed, so the hot-path rule is kept.
3. **The identity comes from the reservation, not from `X-User-Id`.** The callback is not a user request. The service trusts the signed `reservation_id`; the owner is the one stored in the reservation entry.
4. **`payment_ref` is issued by the gateway** and is unique per charge (D-037: uniqueness is enforced in Postgres as an alarm).

**This is what bounds the `payments` list (R-35).** Every incoming `payment_ref` is recorded exactly once (design §5.8), so the list grows by one entry per callback. With signed gateway callbacks, a new entry appears only when the gateway actually took money, so the list length is the number of real charges for that reservation. No client can grow it, and no rate limit on `/complete` is needed (owner decision: rate limiting is not implemented).

Until this is in place, the open `/complete` route is a known gap: R-35 in `docs/risks.md`, together with R-06.
