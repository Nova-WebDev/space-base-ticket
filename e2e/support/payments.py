import httpx


async def start(http: httpx.AsyncClient, reservation_id: str, user_id: str) -> httpx.Response:
    return await http.post(f"/api/payments/reservations/{reservation_id}/start", headers={"X-User-Id": user_id})


async def complete(http: httpx.AsyncClient, reservation_id: str, user_id: str, payment_ref: str) -> httpx.Response:
    return await http.post(f"/api/payments/reservations/{reservation_id}/complete", json={"payment_ref": payment_ref}, headers={"X-User-Id": user_id})
