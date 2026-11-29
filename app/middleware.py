import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.logging_config import current_request_id

REQUEST_ID_HEADER = "X-Request-ID"
VALID_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}")

access_logger = logging.getLogger("app.access")
error_logger = logging.getLogger("app.errors")


def resolve_request_id(incoming_request_id: str | None) -> str:
    if incoming_request_id is not None and VALID_REQUEST_ID_PATTERN.fullmatch(incoming_request_id):
        return incoming_request_id
    return uuid.uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = resolve_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        request_id_token = current_request_id.set(request_id)
        request_started_at = time.perf_counter()
        response_status_code = 500
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                response_status_code = message["status"]
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            error_logger.exception(
                "Unhandled exception",
                extra={"method": scope["method"], "path": scope["path"]},
            )
            if response_started:
                raise
            internal_error_response = JSONResponse(
                {"detail": "Internal server error", "request_id": request_id},
                status_code=500,
            )
            await internal_error_response(scope, receive, send_with_request_id)
        finally:
            access_logger.info(
                "Request completed",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status_code": response_status_code,
                    "duration_ms": round((time.perf_counter() - request_started_at) * 1000, 2),
                },
            )
            current_request_id.reset(request_id_token)
