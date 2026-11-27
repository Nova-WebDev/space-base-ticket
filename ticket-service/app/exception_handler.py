from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from hazelcast.errors import HazelcastError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.kernel.errors import DomainError
from app.logger import logger


def error_body(code: str, message: str, details: dict | None = None) -> dict:
    return {"code": code, "message": message, "details": details or {}}


def validation_details(errors: list[dict]) -> dict:
    return {"errors": [{"location": [str(part) for part in error.get("loc", ())], "message": str(error.get("msg", ""))} for error in errors]}


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def handle_domain_error(_request: Request, error: DomainError) -> JSONResponse:
        return JSONResponse(error_body(error.code, error.message, error.details), status_code=error.status_code)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(error_body("INVALID_REQUEST", "request is invalid", validation_details(error.errors())), status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_request: Request, error: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if error.status_code == 404 else "HTTP_ERROR"
        return JSONResponse(error_body(code, str(error.detail)), status_code=error.status_code)

    @app.exception_handler(HazelcastError)
    async def handle_space_error(_request: Request, error: HazelcastError) -> JSONResponse:
        logger.error(f"space unavailable: {error!r}")
        return JSONResponse(error_body("SPACE_UNAVAILABLE", "the space is temporarily unavailable; retry"), status_code=503)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, error: Exception) -> JSONResponse:
        logger.exception(f"unhandled error: {error}")
        return JSONResponse(error_body("INTERNAL_ERROR", "internal error"), status_code=500)
