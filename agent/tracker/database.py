"""SQLite database setup for the agent."""
from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from tracker.models import Base

_DB_PATH = Path(__file__).parent.parent / "agent.db"
_engine = create_engine(f"sqlite:///{_DB_PATH}", connect_args={"check_same_thread": False})
Base.metadata.create_all(_engine)

# Incremental migrations for existing installations
def _migrate() -> None:
    inspector = inspect(_engine)
    with _engine.begin() as conn:
        cols = {c["name"] for c in inspector.get_columns("activity_samples")}
        if "scroll_clicks" not in cols:
            conn.execute(text(
                "ALTER TABLE activity_samples ADD COLUMN scroll_clicks INTEGER NOT NULL DEFAULT 0"
            ))

_migrate()

SessionLocal = sessionmaker(bind=_engine, autocommit=False, autoflush=False)
