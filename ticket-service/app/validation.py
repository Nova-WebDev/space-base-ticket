from collections.abc import Callable

from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.exception_handler import validation_details
from app.kernel.errors import DomainError


def route_with_validation_error(error_type: type[DomainError], message: str) -> type[APIRoute]:
    class ValidationErrorRoute(APIRoute):
        def get_route_handler(self) -> Callable:
            handler = super().get_route_handler()

            async def handle(request):
                try:
                    return await handler(request)
                except RequestValidationError as error:
                    raise error_type(message, validation_details(error.errors())) from error

            return handle

    return ValidationErrorRoute
