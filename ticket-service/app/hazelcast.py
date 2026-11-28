from hazelcast.asyncio import HazelcastClient
from hazelcast.config import EvictionPolicy, InMemoryFormat

from app.settings import Settings

NEAR_CACHED_MAPS = ("showtimes", "seats")


def near_cache_config(settings: Settings) -> dict:
    if not settings.near_cache_enabled:
        return {}
    entry = {
        "invalidate_on_change": True,
        "in_memory_format": InMemoryFormat.OBJECT,
        "eviction_policy": EvictionPolicy.LRU,
        "eviction_max_size": settings.near_cache_max_size,
        "time_to_live": settings.near_cache_ttl_seconds,
    }
    return {name: dict(entry) for name in NEAR_CACHED_MAPS}


async def create_hazelcast_client(settings: Settings) -> HazelcastClient:
    return await HazelcastClient.create_and_start(
        cluster_name=settings.hz_cluster_name,
        cluster_members=settings.hz_member_list,
        default_int_type="LONG",
        heartbeat_timeout=settings.hz_heartbeat_timeout_seconds,
        operation_backup_timeout=settings.hz_operation_backup_timeout_seconds,
        near_caches=near_cache_config(settings),
    )


def near_cache_statistics(client: HazelcastClient) -> dict:
    caches = client._near_cache_manager.list_near_caches()
    return {cache.name: {key: value for key, value in cache.get_statistics().items() if key != "owned_entry_memory_cost"} for cache in caches}
