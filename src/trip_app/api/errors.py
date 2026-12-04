from starlette.responses import JSONResponse

from trip_app.core.logger import request_id_context


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {"code": code, "message": message, "request_id": request_id_context.get()}
        },
    )
