from app.kernel.errors import DomainError


class UserRequired(DomainError):
    status_code = 401
    code = "USER_REQUIRED"

    def __init__(self):
        super().__init__("X-User-Id header is required")


class InvalidSeats(DomainError):
    status_code = 400
    code = "INVALID_SEATS"


class ShowtimeNotFound(DomainError):
    status_code = 404
    code = "SHOWTIME_NOT_FOUND"

    def __init__(self, showtime_id: str):
        super().__init__("showtime not found", {"showtime_id": showtime_id})


class SaleNotOpen(DomainError):
    status_code = 409
    code = "SALE_NOT_OPEN"

    def __init__(self, showtime_id: str):
        super().__init__("sale is not open yet", {"showtime_id": showtime_id})


class SeatsUnavailable(DomainError):
    status_code = 409
    code = "SEATS_UNAVAILABLE"

    def __init__(self, row: int, col: int, reason: str = "taken"):
        super().__init__("seat is not available", {"seat": {"row": row, "col": col}, "reason": reason})


class ReservationNotFound(DomainError):
    status_code = 404
    code = "RESERVATION_NOT_FOUND"

    def __init__(self, reservation_id: str):
        super().__init__("reservation not found", {"reservation_id": reservation_id})


class ReservationNotCancellable(DomainError):
    status_code = 409
    code = "RESERVATION_NOT_CANCELLABLE"

    def __init__(self, reservation_id: str, status: str):
        super().__init__("only a held reservation can be cancelled", {"reservation_id": reservation_id, "status": status})
