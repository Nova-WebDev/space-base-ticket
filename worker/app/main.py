from fastapi import FastAPI, Request

from app.settings import settings

app = FastAPI()


@app.middleware("http")
async def identify_instance(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Service"] = "worker"
    response.headers["X-Instance"] = settings.instance_name
    return response


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "worker", "instance": settings.instance_name}


@app.get("/api/admin/placeholder")
async def placeholder() -> dict:
    return {"service": "worker", "instance": settings.instance_name}
