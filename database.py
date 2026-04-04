"""
Database layer — async SQLAlchemy + asyncpg for PostgreSQL.

Table: extractions
  id         UUID   (PK, auto-generated)
  filename   TEXT
  pdf_data   BYTEA  (raw PDF binary)
  result     JSONB  (full extraction output)
  created_at TIMESTAMP WITH TIME ZONE
"""

import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, LargeBinary, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

# ------------------------------------------------------------------ #
# Connection
# ------------------------------------------------------------------ #
DB_USER = os.getenv("DB_USER", "mohamedsalah906@gmail.com")
DB_PASS = os.getenv("DB_PASS", "Ql2fNEpdHiWTLty")
DB_HOST = os.getenv("DB_HOST", "142.132.129.157")
DB_PORT = os.getenv("DB_PORT", "30300")
DB_NAME = os.getenv("DB_NAME", "cls_poc")

# asyncpg requires the postgresql+asyncpg:// scheme.
# The '@' in the username must be URL-encoded (%40).
_safe_user = DB_USER.replace("@", "%40")
DATABASE_URL = (
    f"postgresql+asyncpg://{_safe_user}:{DB_PASS}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
)

engine = create_async_engine(DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


# ------------------------------------------------------------------ #
# ORM model
# ------------------------------------------------------------------ #
class Base(DeclarativeBase):
    pass


class Extraction(Base):
    __tablename__ = "extractions"
    __table_args__ = {"schema": "doc_extractor"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    filename = Column(Text, nullable=False)
    pdf_data = Column(LargeBinary, nullable=False)
    result = Column(JSONB, nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


# ------------------------------------------------------------------ #
# Init helper (creates tables if they don't exist)
# ------------------------------------------------------------------ #
async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS doc_extractor"))
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session
