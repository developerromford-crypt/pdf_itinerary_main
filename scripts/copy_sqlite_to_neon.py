"""
One-time copy of the old local SQLite database (storage/romford.db) into the Neon PostgreSQL database.

Copies AI provider settings (saved API keys stay encrypted), itineraries with all versions, days and
activities, chats and messages, and AI usage logs. Google Drive and backup tables are not copied.

Usage (from the project folder, after DATABASE_URL in .env points at Neon):
    .venv\\Scripts\\python.exe scripts\\copy_sqlite_to_neon.py

Safe to run twice: a table that already has rows in Neon is skipped, so nothing is duplicated or overwritten.
"""
import sys
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select, text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.database import Base, engine as neon_engine  # noqa: E402
import backend.models  # noqa: E402,F401 - registers all tables

SQLITE_FILE = ROOT / "storage" / "romford.db"


def _copy_ai_providers(src, dst, table) -> None:
    """The app adds default provider rows on start-up, so update them by name instead of skipping."""
    keep = ("is_enabled", "is_default", "fallback_priority", "default_model", "available_models",
            "api_base_url", "encrypted_api_key")
    rows = [dict(r._mapping) for r in src.execute(select(table))]
    for row in rows:
        existing = dst.execute(select(table.c.id).where(table.c.provider_name == row["provider_name"])).first()
        if existing:
            dst.execute(table.update().where(table.c.id == existing.id).values({k: row[k] for k in keep}))
        else:
            dst.execute(table.insert(), {k: v for k, v in row.items() if k != "id"})
    print(f"  ai_providers: {len(rows)} providers (saved API keys copied, still encrypted)")


def main() -> int:
    if neon_engine.dialect.name != "postgresql":
        print("DATABASE_URL is not a PostgreSQL (Neon) connection string. Nothing copied.")
        return 1
    if not SQLITE_FILE.exists():
        print(f"No old database found at {SQLITE_FILE}. Nothing to copy.")
        return 0

    source = create_engine(f"sqlite:///{SQLITE_FILE.as_posix()}")
    source_tables = set(inspect(source).get_table_names())
    Base.metadata.create_all(bind=neon_engine)
    print(f"Copying into Neon host {neon_engine.url.host}")

    copied_tables = []
    with source.connect() as src, neon_engine.begin() as dst:
        for table in Base.metadata.sorted_tables:  # parents before children (foreign keys)
            if table.name not in source_tables:
                continue
            if table.name == "ai_providers":
                _copy_ai_providers(src, dst, table)
                continue
            if dst.execute(select(func.count()).select_from(table)).scalar():
                print(f"  {table.name}: already has data in Neon, skipped")
                continue
            source_cols = {c["name"] for c in inspect(source).get_columns(table.name)}
            cols = [c for c in table.columns if c.name in source_cols]
            rows = [dict(r._mapping) for r in src.execute(select(*cols))]
            if rows:
                dst.execute(table.insert(), rows)
                copied_tables.append(table.name)
            print(f"  {table.name}: {len(rows)} rows")

        # New rows must get ids after the copied ones
        for name in copied_tables:
            dst.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {name}), 1))"
                )
            )
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
