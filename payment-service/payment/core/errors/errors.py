from app.kernel.errors import DomainError


class UserRequired(DomainError):
    status_code = 401
    code = "USER_REQUIRED"

    def __init__(self):
        super().__init__("X-User-Id header is required")


class InvalidPaymentRequest(DomainError):
    status_code = 400
    code = "INVALID_PAYMENT_REQUEST"


class ReservationNotFound(DomainError):
    status_code = 404
    code = "RESERVATION_NOT_FOUND"

    def __init__(self, reservation_id: str):
        super().__init__("reservation not found", {"reservation_id": reservation_id})


class ReservationExpired(DomainError):
    status_code = 409
    code = "RESERVATION_EXPIRED"

    def __init__(self, reservation_id: str):
        super().__init__("the hold expired before payment started", {"reservation_id": reservation_id})


class ReservationNotActive(DomainError):
    status_code = 409
    code = "RESERVATION_NOT_ACTIVE"

    def __init__(self, reservation_id: str, status: str):
        super().__init__("reservation is no longer active", {"reservation_id": reservation_id, "status": status})


class AlreadyPaid(DomainError):
    status_code = 409
    code = "ALREADY_PAID"

    def __init__(self, reservation_id: str):
        super().__init__("reservation is already paid", {"reservation_id": reservation_id})


class PaymentNotStarted(DomainError):
    status_code = 409
    code = "PAYMENT_NOT_STARTED"

    def __init__(self, reservation_id: str, status: str):
        super().__init__("payment was not started for this reservation", {"reservation_id": reservation_id, "status": status})


class PaymentTooLate(DomainError):
    status_code = 409
    code = "PAYMENT_TOO_LATE"

    def __init__(self, reservation_id: str, payment_ref: str, amount: int, reason: str):
        super().__init__("payment arrived after the reservation ended; it will be refunded", {
            "reservation_id": reservation_id,
            "payment_ref": payment_ref,
            "refund": {"amount": amount, "reason": reason},
        })
