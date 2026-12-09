import asyncio
import logging

from fastapi import APIRouter, Response, status

from app.presentation.api.dependencies import ContainerDep
from app.presentation.api.schemas import HealthOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["Health"])

CHECK_TIMEOUT_SECONDS = 2


@router.get("", response_model=HealthOut)
async def liveness() -> HealthOut:
    """The process is up. Does not touch dependencies."""
    return HealthOut(status="ok")


@router.get("/ready", response_model=HealthOut)
async def readiness(container: ContainerDep, response: Response) -> HealthOut:
    """Checks every dependency (database, Redis). Answers 503 if any is down."""
    checks: dict[str, str] = {}
    for name, check in container.readiness_checks.items():
        try:
            await asyncio.wait_for(check(), timeout=CHECK_TIMEOUT_SECONDS)
            checks[name] = "ok"
        except Exception:
            logger.exception("Readiness check %s failed", name)
            checks[name] = "error"

    healthy = all(result == "ok" for result in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthOut(status="ok" if healthy else "error", checks=checks)
