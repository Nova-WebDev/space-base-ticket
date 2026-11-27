import json
from dataclasses import dataclass

from hazelcast.predicate import equal

ACTIVE = {"held", "paying"}
OWNING = {"held", "paying", "sold"}


@dataclass
class SpaceSnapshot:
    first: dict[str, str]
    seats: dict[tuple[int, int], str | None]
    second: dict[str, str]


async def reservations_of(hz, showtime_id: str) -> dict[str, str]:
    reservations = await hz.get_map("reservations")
    return {key: value.to_string() for key, value in await reservations.entry_set(equal("showtime_id", showtime_id))}


async def seat_values(hz, showtime_id: str, rows: int, cols: int) -> dict[tuple[int, int], str | None]:
    seats = await hz.get_map("seats")
    keys = {f"{showtime_id}:{r}-{c}": (r, c) for r in range(1, rows + 1) for c in range(1, cols + 1)}
    found = await seats.get_all(list(keys))
    return {position: found.get(key) for key, position in keys.items()}


async def snapshot(hz, showtime_id: str, rows: int, cols: int) -> SpaceSnapshot:
    first = await reservations_of(hz, showtime_id)
    seats = await seat_values(hz, showtime_id, rows, cols)
    second = await reservations_of(hz, showtime_id)
    return SpaceSnapshot(first, seats, second)


def check_consistency(snap: SpaceSnapshot) -> list[str]:
    problems = []
    first = {k: json.loads(v) for k, v in snap.first.items()}
    second = {k: json.loads(v) for k, v in snap.second.items()}
    stable = {k for k in first if k in second and snap.first[k] == snap.second[k]}

    for position, value in snap.seats.items():
        if value is None:
            problems.append(f"seat {position} is missing")
            continue
        if value in ("A", "S"):
            continue
        owner = second.get(value) or first.get(value)
        if owner is None:
            problems.append(f"seat {position} held by unknown reservation {value}")
            continue
        if list(position) not in owner["seats"]:
            problems.append(f"seat {position} held by {value} which does not list it")
        if value in stable and not (owner["status"] in ACTIVE or not owner["settled"]):
            problems.append(f"seat {position} still held by {value} in status {owner['status']} settled={owner['settled']}")

    for reservation_id in stable:
        entry = second[reservation_id]
        expected = {"held": reservation_id, "paying": reservation_id}.get(entry["status"])
        if entry["status"] == "sold" and entry["settled"]:
            expected = "S"
        if expected is None:
            continue
        for row, col in entry["seats"]:
            if snap.seats.get((row, col)) != expected:
                problems.append(f"reservation {reservation_id} ({entry['status']}) expects seat {(row, col)}={expected}, found {snap.seats.get((row, col))}")

    owners: dict[tuple[int, int], str] = {}
    for reservation_id, entry in second.items():
        if entry["status"] not in OWNING:
            continue
        for row, col in entry["seats"]:
            if (row, col) in owners:
                problems.append(f"seat {(row, col)} referenced by {owners[(row, col)]} and {reservation_id} in owning states")
            owners[(row, col)] = reservation_id
    return problems
