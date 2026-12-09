import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from app.presentation.api.metrics import HttpMetrics, route_template

logger = logging.getLogger("app.requests")

REQUEST_ID_HEADER = "X-Request-ID"


def register_request_middleware(app: FastAPI, metrics: HttpMetrics) -> None:
    """Per request: one log line, Prometheus metrics and an X-Request-ID header."""

    @app.middleware("http")
    async def observe_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        started = time.perf_counter()
        metrics.in_progress.inc()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            logger.exception(
                "request_id=%s method=%s path=%s status=500",
                request_id,
                request.method,
                request.url.path,
            )
            raise
        finally:
            elapsed = time.perf_counter() - started
            metrics.in_progress.dec()
            metrics.observe(request.method, route_template(request), status, elapsed)

        response.headers[REQUEST_ID_HEADER] = request_id
        logger.info(
            "request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
            request_id,
            request.method,
            request.url.path,
            status,
            elapsed * 1000,
        )
        return response
