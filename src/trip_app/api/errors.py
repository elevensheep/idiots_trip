from pydantic import BaseModel
from starlette.responses import JSONResponse

from trip_app.core.logger import request_id_context


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


def error_responses(*statuses: int) -> dict:
    responses = {
        status: {
            "model": ErrorEnvelope,
            "headers": {"X-Request-ID": {"schema": {"type": "string", "format": "uuid"}}},
        }
        for status in statuses
    }
    if 401 in responses:
        responses[401]["headers"]["WWW-Authenticate"] = {"schema": {"type": "string"}}
    return responses


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {"code": code, "message": message, "request_id": request_id_context.get()}
        },
    )
