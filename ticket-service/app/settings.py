import socket

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    hz_cluster_name: str = "cinema"
    hz_members: str = "hz1:5701,hz2:5701,hz3:5701"
    near_cache_enabled: bool = True
    near_cache_max_size: int = 100000
    near_cache_ttl_seconds: int = 10
    hold_seconds: int = 300
    max_seats_per_reservation: int = 6
    reaper_interval_ms: int = 1000
    settle_grace_ms: int = 5000
    reservation_retention_seconds: int = 3600
    redis_url: str = "redis://redis:6379/0"
    event_channel: str = "events"
    persistence_ringbuffer: str = "persistence-events"
    reservations_map: str = "reservations"
    hz_heartbeat_timeout_seconds: float = 10.0
    max_pending_persistence_tasks: int = 10000
    max_pending_sse_tasks: int = 10000
    hz_operation_backup_timeout_seconds: float = 2.0
    shutdown_drain_seconds: float = 10.0
    log_level: str = "INFO"
    instance_name: str = socket.gethostname()

    @property
    def hz_member_list(self) -> list[str]:
        return [member.strip() for member in self.hz_members.split(",") if member.strip()]


settings = Settings()
