"""SQLite async database setup."""
import asyncio
import logging
import os
import sqlite3
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase

log = logging.getLogger(__name__)

DB_PATH = os.environ.get("DB_PATH", "./husky_edge.db")
DATABASE_URL = f"sqlite+aiosqlite:///{DB_PATH}"

engine = create_async_engine(DATABASE_URL, echo=False)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    pass


async def init_db():
    from db import models  # noqa: F401 — registers all models with Base

    # Step 1: create any tables that don't exist yet
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Step 2: add any columns present in ORM models but missing from the live DB.
    # Uses a plain sqlite3 connection (bypassing aiosqlite) so PRAGMA and ALTER
    # TABLE work synchronously without greenlet complications.
    await asyncio.get_event_loop().run_in_executor(None, _migrate_schema)


def _migrate_schema():
    """Add any ORM columns missing from the live DB using plain sqlite3."""
    from sqlalchemy.dialects import sqlite as sqlite_dialect

    dialect = sqlite_dialect.dialect()
    conn = sqlite3.connect(DB_PATH)
    try:
        for table in Base.metadata.sorted_tables:
            existing = {row[1] for row in conn.execute(f'PRAGMA table_info("{table.name}")')}
            if not existing:
                continue  # table doesn't exist; create_all already handled it

            for col in table.columns:
                if col.name in existing:
                    continue

                col_type = col.type.compile(dialect=dialect)
                if col.default is not None and col.default.is_scalar:
                    val = col.default.arg
                    default = f" DEFAULT '{val}'" if isinstance(val, str) else f" DEFAULT {val}"
                elif col.nullable is False:
                    default = " DEFAULT ''" if any(t in col_type.upper() for t in ("CHAR", "TEXT")) else " DEFAULT 0"
                else:
                    default = ""

                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}{default}'
                conn.execute(ddl)
                log.warning("DB migration: added column %s.%s", table.name, col.name)

        conn.commit()
    finally:
        conn.close()


async def get_db():
    async with SessionLocal() as session:
        yield session
