from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from .config import settings

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

def configure_database(url: str, *, worker: bool = False):
    """Replace the local engine with a request-runtime database connection."""
    global engine, SessionLocal
    engine.dispose()
    options = {"pool_pre_ping": True}
    if worker:
        from sqlalchemy.pool import NullPool
        options["poolclass"] = NullPool
    engine = create_engine(url, **options)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine

class Base(DeclarativeBase):
    pass

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
