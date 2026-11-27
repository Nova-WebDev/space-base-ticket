def seat_key(showtime_id: str, row: int, col: int) -> str:
    return f"{showtime_id}:{row}-{col}"


def seat_keys(showtime_id: str, rows: int, cols: int) -> list[str]:
    return [seat_key(showtime_id, row, col) for row in range(1, rows + 1) for col in range(1, cols + 1)]
