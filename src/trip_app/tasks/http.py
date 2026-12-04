"""Celery 워커가 설정된 FastAPI 서버에 HTTP 요청을 전달한다."""

from typing import Literal

import httpx2
from celery import Celery
from pydantic import BaseModel, ConfigDict, Field, field_validator

from trip_app.core.config import GatewaySettings

API_TASK = "trip_app.api.request"
API_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
REQUEST_HEADERS = {"accept", "authorization", "content-type", "idempotency-key"}
RESPONSE_HEADERS = {
    "cache-control",
    "content-type",
    "retry-after",
    "www-authenticate",
    "x-request-id",
}


class ApiRequest(BaseModel):
    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    query: bytes = Field(repr=False)
    headers: dict[str, str] = Field(repr=False)
    body: bytes = Field(repr=False)

    @field_validator("path")
    @classmethod
    def api_path(cls, value: str) -> str:
        if (
            not value.startswith("/api/v1/")
            or "\\" in value
            or any(segment in {".", ".."} for segment in value.split("/"))
        ):
            raise ValueError("지원하는 버전 API 경로를 지정하세요.")
        return value


class ApiResponse(BaseModel):
    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    status_code: int
    headers: dict[str, str] = Field(repr=False)
    body: bytes = Field(repr=False)


def register_http_tasks(app: Celery, settings: GatewaySettings) -> None:
    upstream = settings.api_upstream_origin

    @app.task(name=API_TASK, shared=False, throws=(RuntimeError, TimeoutError))
    def forward_api_request(payload: dict) -> dict:
        request = ApiRequest.model_validate(payload)
        url = upstream.copy_with(path=request.path, query=request.query)
        headers = {
            key: value for key, value in request.headers.items() if key.lower() in REQUEST_HEADERS
        }
        try:
            with httpx2.Client(
                timeout=settings.api_forward_timeout_seconds,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.request(
                    request.method, url, headers=headers, content=request.body
                )
        except httpx2.TimeoutException:
            raise TimeoutError("FastAPI 서버 응답 시간이 초과됐습니다.") from None
        except httpx2.HTTPError:
            raise RuntimeError("FastAPI 서버에 연결하지 못했습니다.") from None

        response_headers = {
            key: value for key, value in response.headers.items() if key in RESPONSE_HEADERS
        }
        if response.has_redirect_location:
            location = url.join(response.headers["location"])
            if location.copy_with(raw_path=b"/") == upstream.copy_with(raw_path=b"/"):
                response_headers["location"] = location.raw_path.decode("ascii")
        return ApiResponse(
            status_code=response.status_code, headers=response_headers, body=response.content
        ).model_dump(mode="json")
