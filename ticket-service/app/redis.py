import redis.asyncio as redis


def single_connection_client(url: str, client_name: str | None = None) -> redis.Redis:
    pool = redis.ConnectionPool.from_url(url, max_connections=1, decode_responses=True, health_check_interval=30, socket_connect_timeout=2, socket_timeout=2, client_name=client_name)
    return redis.Redis(connection_pool=pool)
