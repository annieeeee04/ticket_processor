from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.config import settings


def sqlalchemy_url(url: str) -> str:
    """Accept the plain postgresql:// URL Neon hands out and use the psycopg 3 driver."""
    for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    raise ValueError("DATABASE_URL must start with postgresql://")


def make_engine(url: str) -> Engine:
    # One connection per Lambda instance is enough, and keeps Neon's connection count low.
    return create_engine(sqlalchemy_url(url), pool_size=1, max_overflow=0, pool_pre_ping=True)


@lru_cache
def get_engine() -> Engine:
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not set")
    return make_engine(settings.database_url)
