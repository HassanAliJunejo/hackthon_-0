"""
app/database.py — Async SQLite database setup.
Uses aiosqlite for fully async operations with FastAPI.
"""

import os
from pathlib import Path
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase

# Database file lives in the project root
_DB_DIR = Path(__file__).resolve().parent.parent
DB_URL = f"sqlite+aiosqlite:///{_DB_DIR / 'posts.db'}"

# Engine — pool_size=1 for SQLite (it doesn't support concurrent writes)
engine = create_async_engine(
    DB_URL,
    echo=False,
    connect_args={"check_same_thread": False},
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:  # type: ignore[misc]
    """FastAPI dependency — yields an async session per request."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Create all tables on startup."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
