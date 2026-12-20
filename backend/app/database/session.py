from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.config import AppConfig
from app.database.models import Base

_engine = None
SessionLocal = None


def init_db(cfg: AppConfig):
    """Create engine + schema. Callable repeatedly (tests re-init with tmp dirs)."""
    global _engine, SessionLocal
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    _engine = create_engine(f"sqlite:///{cfg.db_path}",
                            connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(_engine, "connect")
    def _pragma(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")   # required for ON DELETE CASCADE
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    Base.metadata.create_all(_engine)
    return _engine


def get_db():
    assert SessionLocal is not None, "init_db() must run first (app lifespan)"
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
