import os
import time
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.exc import OperationalError

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg2://datatrust:datatrust@localhost:5433/datatrust",
)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def _ensure_schema_compatibility() -> None:
    """Small compatibility migration for local Docker runs without Alembic.

    The project is usually started from scratch, but this keeps old v10 Docker
    volumes working after adding moderation and license PDF fields.
    """
    table_columns = {
        "datasets": {
            "license_filename": "VARCHAR(255)",
            "license_stored_path": "VARCHAR(500)",
            "license_content_type": "VARCHAR(120)",
            "moderation_status": "VARCHAR(32) DEFAULT 'approved'",
            "moderation_note": "TEXT",
            "moderator_address": "VARCHAR(80)",
            "moderated_at": "TIMESTAMP",
            "seller_user_id": "INTEGER",
        },
        "purchases": {
            "buyer_user_id": "INTEGER",
        },
        "reviews": {
            "reviewer_user_id": "INTEGER",
        },
        "transaction_logs": {
            "actor_user_id": "INTEGER",
        },
    }

    with engine.begin() as conn:
        inspector = inspect(conn)
        table_names = set(inspector.get_table_names())
        for table_name, columns in table_columns.items():
            if table_name not in table_names:
                continue
            existing = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, column_type in columns.items():
                if column_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"))


def init_db_with_retry(max_attempts: int = 30, delay_seconds: int = 2) -> None:
    from app.models import Base as ModelsBase

    for attempt in range(1, max_attempts + 1):
        try:
            ModelsBase.metadata.create_all(bind=engine)
            _ensure_schema_compatibility()
            return
        except OperationalError as exc:
            if attempt == max_attempts:
                raise
            print(f"[db] Database is not ready yet ({attempt}/{max_attempts}): {exc}")
            time.sleep(delay_seconds)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
