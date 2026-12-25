from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import config

_kwargs = {"future": True, "pool_pre_ping": True}
if config.DATABASE_URL.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
engine = create_engine(config.DATABASE_URL, **_kwargs)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


class Base(DeclarativeBase):
    pass


def now() -> datetime:
    """Naive UTC timestamps everywhere (SQLite-safe)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@contextmanager
def session_scope():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    from . import models  # noqa: F401
    Base.metadata.create_all(engine)
    # Existing databases predate optional per-item profiles.  create_all cannot
    # add columns, so add this one defensively (SQLite and PostgreSQL/others).
    if engine.dialect.name == "sqlite":
        with engine.begin() as conn:
            cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(cart_items)").fetchall()}
            if "member_profile" not in cols:
                conn.exec_driver_sql("ALTER TABLE cart_items ADD COLUMN member_profile JSON")
    elif engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS member_profile JSON"
            )
