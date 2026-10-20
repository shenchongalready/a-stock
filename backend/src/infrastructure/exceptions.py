from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.infrastructure.llm_client import LLMClientError
from src.infrastructure.responses import error_response
from src.infrastructure.task_errors import TaskConcurrencyConflict


class AppError(Exception):
    def __init__(
        self,
        message: str,
        code: str = "ERROR",
        *,
        status_code: int = 400,
        data: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.data = data


def _detail_response(status_code: int, detail: Any, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": jsonable_encoder(detail)},
        headers=headers,
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return _detail_response(exc.status_code, exc.detail, getattr(exc, "headers", None))


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return _detail_response(422, exc.errors())


async def lookup_error_handler(request: Request, exc: LookupError) -> JSONResponse:
    return _detail_response(404, str(exc))


async def llm_client_error_handler(request: Request, exc: LLMClientError) -> JSONResponse:
    return _detail_response(400, str(exc))


async def task_concurrency_conflict_handler(request: Request, exc: TaskConcurrencyConflict) -> JSONResponse:
    return _detail_response(409, str(exc))


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_response(exc.message, code=exc.code, data=exc.data),
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(LookupError, lookup_error_handler)
    app.add_exception_handler(LLMClientError, llm_client_error_handler)
    app.add_exception_handler(TaskConcurrencyConflict, task_concurrency_conflict_handler)
    app.add_exception_handler(AppError, app_error_handler)
