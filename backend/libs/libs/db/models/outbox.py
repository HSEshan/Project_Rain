from datetime import datetime

from libs.db.base import Base, generate_timestamp
from sqlalchemy import JSON, BigInteger, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column


class OutboxEvent(Base):
    """An event waiting to be sent, see `libs.db.outbox`. Deleted once it has been."""

    __tablename__ = "outbox"

    # SQLite, which the service tests use, only numbers a plain INTEGER key
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True
    )
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=generate_timestamp
    )
