# Hazelcast Python client: verified facts

Every fact below was verified on **2026-11-27** against a real 3-member cluster (`hz1`, `hz2`, `hz3`, `Members {size:3}`) started from `hazelcast/hazelcast.yaml`, with a throwaway spike (`scripts/spike/`, deleted at the end of Phase 0 as `docs/phases.md` requires; it was never committed; these notes are its record). The facts the code depends on are re-verified continuously by the integration tests of each service.

## Owner decisions taken on these findings (2026-11-27)

- **C1:** seat keys are plain strings `"{showtime_id}:{row}-{col}"`; seats are spread over partitions; no co-location (design §3.1).
- **C2:** ticket-service never calls `get_all` on a near-cached map; the seat map uses per-key `get` with `asyncio.gather`; near cache `time_to_live = NEAR_CACHE_TTL_SECONDS` (default 10) bounds staleness after lost invalidations (design §3.6, CLAUDE.md rule 7).

## Pinned versions

| Component | Version |
|---|---|
| Member image | `hazelcast/hazelcast:5.7.0-slim` (Hazelcast 5.7.0, OpenJDK 25.0.2) |
| Python client | `hazelcast-python-client==5.7.0` on Python 3.14 |

Client and member are the same 5.7 line. The client connected to all 3 members and every operation below worked.

## 1. Asyncio API and near cache

- **Native asyncio API exists:** `from hazelcast.asyncio import HazelcastClient`, then `client = await HazelcastClient.create_and_start(**config)`. `await client.get_map(name)` and `await client.get_ringbuffer(name)` are coroutines, and every proxy method is `async def`. No future-to-asyncio bridging is needed. The class docstring says: *"Asyncio client is not thread-safe, do not access it from other threads."*
- `client.partition_service.get_partition_id(key)` is a **coroutine** in the asyncio client.
- A blocking `read_many(min_count=1)` on an empty ringbuffer does not block the event loop (a 10 ms ticker ran 189 times in 2 s).
- **Near cache is supported** by the asyncio client. With `near_caches={...}` configured, `get_map` returns `MapFeatNearCache`. Config keys: `invalidate_on_change`, `in_memory_format` (`InMemoryFormat.OBJECT`), `eviction_policy` (`EvictionPolicy.LRU`), `eviction_max_size`, `time_to_live`, `max_idle`. The defaults are `BINARY` and max size 10000.

## 2. Map operations (exact names and return values)

| Call | Result |
|---|---|
| `await m.put_if_absent(k, v)` | `None` if k was absent (stored). Otherwise the existing value, with no write. |
| `await m.replace_if_same(k, old, new)` | `True` if the stored value equals `old`, then replaced. `False` on mismatch. `False` on a missing key, which is not created. |
| `await m.remove_if_same(k, v)` | `True` if equal, then removed. `False` on mismatch or a missing key. |
| `await m.put_all(dict)` | `None`. 2500 entries written in one call. |
| `await m.get_all(keys)` | `dict` of **present keys only**. Missing keys are omitted. `get_all([])` returns `{}`. |
| `await m.key_set(pred)` / `await m.entry_set(pred)` | list of keys, or list of `(key, value)` tuples |

## 3. `HazelcastJsonValue` CAS

- `get` returns a `HazelcastJsonValue`. **`replace_if_same(k, value_from_get, new)` succeeds.**
- After the stored value changes, a CAS with the stale read **fails**.
- The comparison is **byte-exact on the JSON string**. Re-ordered keys fail, and different whitespace fails. A new `HazelcastJsonValue` built from the *identical* string succeeds. This confirms CLAUDE.md rule 5: always pass the object returned by `get`.
- `HazelcastJsonValue(dict)` serializes with `json.dumps` defaults (`{"a": 1, "b": null}`, with spaces).
- `remove_if_same(k, value_from_get)` succeeds.

## 4. Predicates on `HazelcastJsonValue`

Module `hazelcast.predicate`. The names are **`less_or_equal`, `greater_or_equal`, `in_`, `equal`, `and_`, `sql`** (there is no `less_than_or_equal`).

- **The client must be created with `default_int_type="LONG"`.** With the default (`INT`), any predicate argument above 2^31, for example an epoch-ms timestamp, raises `HazelcastSerializationError: 'i' format requires -2147483648 <= number <= 2147483647`.
- With `LONG`, all of these return exactly the expected keys:
  - `and_(in_("status", "held", "paying"), less_or_equal("expires_at", now))` (inclusive at `== now`)
  - `and_(equal("settled", False), in_("status", "sold", "expired", "cancelled"), less_or_equal("updated_at", now - grace))`
  - `and_(equal("settled", True), in_(...), less_or_equal("updated_at", now - retention))`
  - `sql("status IN ('held','paying') AND expires_at <= <now>")`
- Boolean `equal("settled", False)` works. `equal("settled", "false")` (a string) also matched the same 6 entries, because the member converts it. The code should still pass a Python `bool`.
- **The indexes apply.** Member metrics (diagnostics, `map.index.*`): of 206 queries on `reservations` per member, 205 were `indexedQueryCount`, and both `reservations_status` (HASH) and `reservations_expires_at` (SORTED) show matching `hitCount`. The single non-indexed query was the probe on `settled` alone, which has no index.

## 5. Ringbuffer

- `persistence-events` reported `capacity() == 200000` (Phase 0 config; since Phase 6 it is 440000, design §3.3). An empty ringbuffer has `head_sequence() == 0` and `tail_sequence() == -1`.
- `add(item, OVERFLOW_POLICY_FAIL)` (constant in `hazelcast.proxy.ringbuffer`) returns the new sequence.
- With a TTL configured and the ringbuffer full of unexpired items, FAIL returns **`-1`**, does not overwrite, and leaves head and tail unchanged.
- `read_many(start, min_count, max_count)` returns a `ReadResult`: `read_count`, `size`, `next_sequence_to_read_from`, `get_sequence(i)`, and it is iterable over items.
  - `max_count > 1000` raises `AssertionError: max count can't be greater than 1000`, so `PERSIST_BATCH_MAX = 500` is fine.
  - `max_count > capacity` raises `AssertionError` client-side.
  - `start < head` **clamps to head** (no StaleSequence error). The consumer must compare `get_sequence(0)` with `last_sequence + 1` to detect a gap.
  - `start > tail + 1` blocks until items arrive.
- TTL expiry: after the TTL passed, head moved past the expired items (`head=5, tail=4`, so the buffer is empty).

## 6. Near cache behaviour

- **Invalidation properties (5.7.0, names confirmed in `ClusterProperty` and in member diagnostics):** `hazelcast.map.invalidation.batch.enabled`, `hazelcast.map.invalidation.batch.size`, `hazelcast.map.invalidation.batchfrequency.seconds`. With `batch.enabled=false`, a remote `replace_if_same` became visible in another client's near cache in **p50 0.6 ms, p99 2.3 ms, max 2.7 ms** (120 of 120 keys under 1 s).
- **Missing keys are cached:** `get(absent)` stores `None` in the near cache, and the second `get` is a near-cache hit. A remote `put` invalidates it in under 1 ms. `get_all` does not cache missing keys.
- A race between `get` and a remote write leaving a stale value was **not observed** (0/300 `get` trials, 0/100 `get_all` trials). The client has no near-cache reservation or repair mechanism (no metadata or sequence tracking), so it is not ruled out in theory.
- The near cache is cleared only on a cluster restart (`_on_cluster_restart`). Invalidations lost while one member fails are not repaired. This is unverified and should be checked in the Phase 5 chaos test.

## 7. CONTRADICTIONS with `docs/design.md`

### C1. `@` partition-aware string keys do not co-locate (design §3.1)

- Seat keys `"{row}-{col}@{showtime_id}"` for a 10×12 hall landed on **~98 different partitions** (out of 271). The partition of `r-c@sid` does not equal the partition of `sid`.
- Cause (client source `serialization/service.py`): the client derives a partition key only from objects that have a `get_partition_key()` method. It applies `string_partition_strategy` (the `@` rule) only to proxy names, never to map keys.
- Effect: a seat-map `get_all` over 120 seats is split into one invocation per partition, about **16 ms per call** on this machine. A multi-seat reserve runs on several partition threads. Correctness is unaffected, because every seat is still a CAS, sorting still prevents mutual half-holds, and rollback still works. The "why" in §3.1 does not hold.
- Probed as information only, not adopted: a `str` subclass with `get_partition_key()` does co-locate (1 partition) and still serializes as a Java `String`. However, its bytes carry a different partition-hash header, so **the same key written as a plain `str` is a different entry** (`get` returns None, CAS fails, `size` 121). It would work only if every writer and reader in all three services uses the wrapper. `key_set` returns plain `str`.

### C2. The near cache never serves `get_all` (design §2, §3.6, §5.2)

- `get_all` on a near-cached map **does not populate** the near cache: 120 misses on every call, 0 entries. This is identical in the classic (non-asyncio) client.
- If entries are already near-cached (populated by `get`), **`get_all` raises `ValueError: dictionary update sequence element #0 has length 40; 2 is required`**. This is a client bug that merges near-cache hits as tuples. It reproduces in both the asyncio and the classic client. It also happens with a mix of cached and uncached keys.
- So "seat map served from near cache, zero network calls in steady state" cannot be achieved with `get_all`. With near cache enabled, any prior `get` of a seat key (for example, by another code path) breaks the seat map.
- What does work: per-key `get` is served from the near cache after the first read, with fast invalidation.

## 8. Other facts the code will rely on

- Configure every client with `default_int_type="LONG"` (see §4).
- The cluster name can be overridden on members with env `HZ_CLUSTERNAME`. Verified: a member started with `HZ_CLUSTERNAME=probe-name` logged `Cluster name: probe-name` despite `cluster-name: cinema` in the YAML. The config file is selected with `HAZELCAST_CONFIG`.
- Member readiness: `curl -sf http://localhost:5701/hazelcast/health/ready`, with REST enabled for the `HEALTH_CHECK` endpoint group only.

## 9. Failure behaviour verified in Phase 5 (chaos test 11, `SIGKILL` of one member)

- **Client defaults (5.7.0), printed from `hazelcast.config.Config()`:** `operation_backup_timeout = 5.0`, `fail_on_indeterminate_operation_state = False`, `backup_ack_to_client_enabled = True`, `invocation_retry_pause = 1.0`, `redo_operation = False`, `connection_timeout = 5.0`.
- **Detection:** with `hazelcast.heartbeat.interval.seconds: 1` and `hazelcast.max.no.heartbeat.seconds: 10`, members logged `Removing Member [hz2]` about 10.9 s after its last heartbeat, then promoted 90 backups in 8 ms.
- **Stall:** requests touching the dead member's partitions wait until it is removed. The slowest request was about 10.1–10.7 s. With the default `operation_backup_timeout`, 5 of 17 runs had requests about 5 s slower (15.05–15.14 s). With `operation_backup_timeout = 2` (D-033), 11 runs had 9.44–10.93 s. Lowering `connection_timeout` had no measurable effect.
- **Errors:** requests whose connection dropped got `TargetDisconnectedError` (a `HazelcastError`), mapped to 503 `SPACE_UNAVAILABLE`. That was 1–4 of 300 requests per run.
- **A non-idempotent operation can be applied twice.** During the failover hz1 logged member-side `ReplaceIfSameOperation` invocations on `seats` with `invokeCount=7` and `ResponseAlreadySentException`. A `replace_if_same` that already applied can therefore return `False` to its caller. This happens even though the client does not redo it (`redo_operation = False`), because the re-invocation is on the member side. Consequence and handling: D-032, R-29.
- **Near-cache statistics:** the asyncio client exposes no public stats call, but `client._near_cache_manager.list_near_caches()` returns `NearCache` objects whose `get_statistics()` returns `hits`, `misses`, `evictions`, `expirations`, `invalidations`, `invalidation_requests` and `owned_entry_count` (D-034). In the TTL benchmark, `expirations` stayed 0 even though entries expired. An expired entry is counted as a **miss** on the next `get`.
