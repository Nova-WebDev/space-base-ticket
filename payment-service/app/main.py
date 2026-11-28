from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from fastapi import FastAPI, Request

from app.exception_handler import install_exception_handlers
from app.settings import Settings, settings
from di.container import Container, build_container
from routers.payments_router import router as payments_router

SERVICE_NAME = "payment-service"


def create_app(container_factory: Callable[[Settings], AbstractAsyncContextManager[Container]] = build_container) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        async with container_factory(settings) as container:
            application.state.container = container
            yield

    application = FastAPI(lifespan=lifespan)

    @application.middleware("http")
    async def identify_instance(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Service"] = SERVICE_NAME
        response.headers["X-Instance"] = settings.instance_name
        return response

    @application.get("/health")
    async def health() -> dict:
        return {"status": "ok", "service": SERVICE_NAME, "instance": settings.instance_name}

    @application.get("/stats/tasks")
    async def task_stats(request: Request) -> dict:
        extras = request.app.state.container.extras
        return {"instance": settings.instance_name, "persistence": extras["runner"].statistics(), "sse": extras["publisher"].statistics()}

    install_exception_handlers(application)
    application.include_router(payments_router)
    return application


app = create_app()
