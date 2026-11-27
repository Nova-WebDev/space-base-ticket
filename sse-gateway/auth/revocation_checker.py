from message_broker.redis_client import redis_client


class RevocationChecker:
    @staticmethod
    def _key(public_id: str) -> str:
        return f"auth:revoked:{public_id}"

    async def is_revoked(self, public_id: str, issued_at: int) -> bool:
        client = await redis_client.get_client()
        raw = await client.get(self._key(public_id))
        return raw is not None and issued_at <= int(raw)


revocation_checker = RevocationChecker()
