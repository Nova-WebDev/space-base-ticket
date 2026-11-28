import os

BASE_URL = os.environ.get("BASE_URL", "http://nginx")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://cinema:cinema@postgres:5432/cinema")
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
HZ_CLUSTER_NAME = os.environ.get("HZ_CLUSTER_NAME", "cinema-test")
HZ_MEMBERS = [member for member in os.environ.get("HZ_MEMBERS", "hz1:5701,hz2:5701,hz3:5701").split(",") if member]
DEV_PRIVATE_KEY = os.environ.get("DEV_PRIVATE_KEY", "/keys/private_key.pem")
JWT_AUDIENCE = os.environ.get("JWT_AUDIENCE", "cinema")
HOLD_SECONDS = int(os.environ.get("HOLD_SECONDS", "3"))
PAYMENT_EXTENSION_SECONDS = int(os.environ.get("PAYMENT_EXTENSION_SECONDS", "3"))
COMPOSE_PROJECT_NAME = os.environ.get("COMPOSE_PROJECT_NAME", "cinema-test")
NEAR_CACHE_TTL_SECONDS = int(os.environ.get("NEAR_CACHE_TTL_SECONDS", "10"))
