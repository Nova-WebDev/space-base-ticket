from hazelcast.asyncio import HazelcastClient

from app.settings import Settings


async def create_hazelcast_client(settings: Settings) -> HazelcastClient:
    return await HazelcastClient.create_and_start(
        cluster_name=settings.hz_cluster_name,
        cluster_members=settings.hz_member_list,
        default_int_type="LONG",
        heartbeat_timeout=settings.hz_heartbeat_timeout_seconds,
        operation_backup_timeout=settings.hz_operation_backup_timeout_seconds,
    )
