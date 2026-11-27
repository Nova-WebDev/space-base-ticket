from fastapi import APIRouter, Depends

from app.validation import route_with_validation_error
from di.container import Container
from di.dependencies import current_user_id, get_container
from payment.core.errors.errors import InvalidPaymentRequest
from schemas.payments import CompletePaymentRequest, PaymentCompletedResponse, PaymentStartedResponse

router = APIRouter(prefix="/api/payments", route_class=route_with_validation_error(InvalidPaymentRequest, "payment request is invalid"))


@router.post("/reservations/{reservation_id}/start", response_model=PaymentStartedResponse)
async def start_payment(reservation_id: str, user_id: str = Depends(current_user_id), container: Container = Depends(get_container)) -> PaymentStartedResponse:
    return PaymentStartedResponse.of(await container.start_payment.execute(reservation_id, user_id))


@router.post("/reservations/{reservation_id}/complete", response_model=PaymentCompletedResponse)
async def complete_payment(reservation_id: str, body: CompletePaymentRequest, user_id: str = Depends(current_user_id), container: Container = Depends(get_container)) -> PaymentCompletedResponse:
    return PaymentCompletedResponse.of(await container.complete_payment.execute(reservation_id, user_id, body.payment_ref))
