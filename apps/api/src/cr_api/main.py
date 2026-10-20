import logging
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from cr_core.config import Settings, get_settings
from cr_core.database import create_db_engine, database_health
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

logger = logging.getLogger("cr.api")


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    service: str = "cr-api"


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
    request_id: str


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        engine.dispose()

    app = FastAPI(title="CR API", version="0.1.0", lifespan=lifespan)

    def error(request: Request, status: int, code: str, message: str):
        return JSONResponse(
            status_code=status,
            content=ErrorResponse(
                error=ErrorDetail(code=code, message=message), request_id=request.state.request_id
            ).model_dump(),
            headers={"X-Request-ID": request.state.request_id},
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        try:
            request.state.request_id = str(UUID(request.headers.get("x-request-id", "")))
        except ValueError:
            request.state.request_id = str(uuid4())
        try:
            response = await call_next(request)
        except Exception:
            logger.error("request_failed request_id=%s", request.state.request_id)
            response = error(request, 500, "INTERNAL_ERROR", "Internal service error")
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        return error(request, 422, "INVALID_REQUEST", "Request validation failed")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return error(request, exc.status_code, "HTTP_ERROR", "Request could not be completed")

    @app.get("/health/live", response_model=Health)
    def live():
        return Health(status="ok")

    @app.get("/health/ready", response_model=Health, responses={503: {"model": ErrorResponse}})
    async def ready(request: Request):
        try:
            await run_in_threadpool(database_health, engine)
        except Exception:
            logger.warning("database_not_ready request_id=%s", request.state.request_id)
            return error(request, 503, "DATABASE_NOT_READY", "Database or migration unavailable")
        return Health(status="ready")

    return app
