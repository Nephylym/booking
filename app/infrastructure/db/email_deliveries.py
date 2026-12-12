from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.application.email_delivery import ClaimResult, DeliveryStatus
from app.infrastructure.db.tables import EmailDeliveryTable as Delivery


class SqlEmailDeliveryLog:
    """The email_deliveries table. Each call is its own short transaction, so a
    claim is visible to other workers the moment it is made."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def claim(
        self, key: str, recipient: str, now: datetime, lease_until: datetime
    ) -> ClaimResult:
        # One atomic statement: insert a new claim, or take over an existing row
        # only if its last attempt failed or its lease has run out. Concurrent
        # callers queue on the unique index, so at most one of them succeeds.
        statement = (
            insert(Delivery)
            .values(
                idempotency_key=key,
                recipient=recipient,
                status=DeliveryStatus.SENDING,
                attempts=1,
                lease_until=lease_until,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[col(Delivery.idempotency_key)],
                set_={
                    "status": DeliveryStatus.SENDING,
                    "attempts": col(Delivery.attempts) + 1,
                    "lease_until": lease_until,
                    "recipient": recipient,
                    "updated_at": now,
                },
                where=or_(
                    col(Delivery.status) == DeliveryStatus.FAILED,
                    (col(Delivery.status) == DeliveryStatus.SENDING)
                    & (col(Delivery.lease_until) < now),
                ),
            )
            .returning(col(Delivery.id))
        )
        async with self._session_factory() as session, session.begin():
            claimed = (await session.exec(statement)).first()
            if claimed is not None:
                return ClaimResult.CLAIMED
            status = (
                await session.exec(
                    select(Delivery.status).where(col(Delivery.idempotency_key) == key)
                )
            ).one()
        if status == DeliveryStatus.SENT:
            return ClaimResult.ALREADY_SENT
        return ClaimResult.IN_PROGRESS

    async def mark_sent(self, key: str, at: datetime) -> None:
        await self._update(
            key,
            status=DeliveryStatus.SENT,
            sent_at=at,
            lease_until=None,
            last_error=None,
            updated_at=at,
        )

    async def mark_failed(self, key: str, error: str, at: datetime) -> None:
        await self._update(
            key, status=DeliveryStatus.FAILED, lease_until=None, last_error=error, updated_at=at
        )

    async def _update(self, key: str, **values: object) -> None:
        statement = (
            update(Delivery)
            .where(
                col(Delivery.idempotency_key) == key,
                col(Delivery.status) == DeliveryStatus.SENDING,
            )
            .values(**values)
        )
        async with self._session_factory() as session, session.begin():
            await session.exec(statement)
