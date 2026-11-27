import asyncio
import json
import uuid

import httpx
import redis.asyncio as redis

from support.settings import BASE_URL, REDIS_URL
from support.sse import SseListener


async def test_cluster_has_three_members(hz):
    assert len(hz.cluster_service.get_members()) == 3


async def test_nginx_routes_each_prefix_to_its_service(http):
    responses = {
        "/api/tickets/": "ticket-service",
        "/api/payments/": "payment-service",
        "/api/admin/": "worker",
    }
    for prefix, service in responses.items():
        response = await http.get(prefix + "does-not-exist")
        assert response.status_code == 404
        assert response.headers["x-service"] == service


async def test_ticket_requests_round_robin_across_three_replicas():
    instances = set()
    for _ in range(9):
        async with httpx.AsyncClient(base_url=BASE_URL) as client:
            response = await client.get("/api/tickets/does-not-exist")
            instances.add(response.headers["x-instance"])
    assert len(instances) == 3


async def test_sse_requires_a_token(http):
    response = await http.get("/sse")
    assert response.status_code == 401


async def test_sse_delivers_user_targeted_events_only_to_that_user():
    alice = await SseListener(f"alice-{uuid.uuid4()}").start()
    bob = await SseListener(f"bob-{uuid.uuid4()}").start()
    publisher = redis.from_url(REDIS_URL)
    try:
        envelope = {"targets": [alice.user_id], "event": "probe.user", "scope": "test", "meta": {}, "data": {"n": 1}}
        broadcast = {"targets": ["*"], "event": "probe.all", "scope": "test", "meta": {}, "data": {"n": 2}}
        await publisher.publish("events", json.dumps(envelope))
        await publisher.publish("events", json.dumps(broadcast))
        await alice.wait_for("probe.user")
        await alice.wait_for("probe.all")
        await bob.wait_for("probe.all")
        await asyncio.sleep(0.3)
        assert bob.matching("probe.user") == []
    finally:
        await alice.stop()
        await bob.stop()
        await publisher.aclose()
