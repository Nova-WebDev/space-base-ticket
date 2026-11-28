import socket

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    hz_cluster_name: str = "cinema"
    hz_members: str = "hz1:5701,hz2:5701,hz3:5701"
    database_url: str
    loader_interval_ms: int = 1000
    persist_batch_max: int = 500
    persistence_ringbuffer: str = "persistence-events"
    consumer_name: str = "persistence-events"
    hz_heartbeat_timeout_seconds: float = 10.0
    hz_operation_backup_timeout_seconds: float = 2.0
    log_level: str = "INFO"
    instance_name: str = socket.gethostname()

    @property
    def hz_member_list(self) -> list[str]:
        return [member.strip() for member in self.hz_members.split(",") if member.strip()]


settings = Settings()
