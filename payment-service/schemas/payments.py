from pydantic import BaseModel, ConfigDict, StrictStr

from app.kernel.timefmt import ms_to_iso
from payment.core.entities.reservation import Reservation


class CompletePaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_ref: StrictStr


class PaymentStartedResponse(BaseModel):
    reservation_id: str
    status: str
    amount: int
    expires_at: str

    @classmethod
    def of(cls, reservation: Reservation) -> "PaymentStartedResponse":
        return cls(reservation_id=reservation.id, status=reservation.status.value, amount=reservation.amount, expires_at=ms_to_iso(reservation.expires_at))


class PaymentCompletedResponse(BaseModel):
    reservation_id: str
    status: str
    payment_ref: str

    @classmethod
    def of(cls, reservation: Reservation) -> "PaymentCompletedResponse":
        return cls(reservation_id=reservation.id, status="paid", payment_ref=reservation.paid_payment.ref)
