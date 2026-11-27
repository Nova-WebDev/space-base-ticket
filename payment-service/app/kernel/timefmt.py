from datetime import UTC, datetime


def to_iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ms_to_iso(epoch_ms: int) -> str:
    return to_iso(datetime.fromtimestamp(epoch_ms / 1000, UTC))
