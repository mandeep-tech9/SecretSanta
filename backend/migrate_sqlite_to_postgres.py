"""Copy the existing Secret Santa SQLite database into an empty PostgreSQL DB.

Run from the backend directory with POSTGRES_DATABASE_URL set. The target is
never cleared or overwritten; use a new empty PostgreSQL database.
"""

import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select, text

from app.database import Base
from app import models  # noqa: F401 - register all model tables on Base.metadata


def main() -> int:
    source_path = Path(sys.argv[1] if len(sys.argv) > 1 else "secret_santa.db").resolve()
    target_url = os.environ.get("POSTGRES_DATABASE_URL", "")
    if not target_url.startswith(("postgresql://", "postgresql+psycopg://")):
        print("Set POSTGRES_DATABASE_URL to a PostgreSQL connection URL.", file=sys.stderr)
        return 2
    if not source_path.is_file():
        print(f"SQLite source database not found: {source_path}", file=sys.stderr)
        return 2

    source = create_engine(f"sqlite:///{source_path.as_posix()}")
    target = create_engine(target_url, pool_pre_ping=True)
    tables = list(Base.metadata.sorted_tables)

    try:
        source_tables = set(inspect(source).get_table_names())
        missing = [table.name for table in tables if table.name not in source_tables]
        if missing:
            print(f"SQLite database is missing expected tables: {', '.join(missing)}", file=sys.stderr)
            return 2

        target_tables = set(inspect(target).get_table_names())
        occupied = []
        for table in tables:
            if table.name in target_tables:
                count = target.scalar(select(func.count()).select_from(table))
                if count:
                    occupied.append(f"{table.name} ({count} rows)")
        if occupied:
            print(
                "Refusing to overwrite non-empty PostgreSQL tables: " + ", ".join(occupied),
                file=sys.stderr,
            )
            return 2

        Base.metadata.create_all(target)
        copied = {}
        with source.connect() as source_conn, target.begin() as target_conn:
            for table in tables:
                total = 0
                rows = source_conn.execute(select(table)).mappings()
                for batch in rows.partitions(500):
                    values = [dict(row) for row in batch]
                    if values:
                        target_conn.execute(table.insert(), values)
                        total += len(values)
                copied[table.name] = total

            for table in tables:
                if "id" not in table.c:
                    continue
                quoted = target.dialect.identifier_preparer.quote(table.name)
                target_conn.execute(
                    text(
                        "SELECT setval(pg_get_serial_sequence(:table_name, 'id'), "
                        f"COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {quoted}"
                    ),
                    {"table_name": table.name},
                )

        print("SQLite data copied to PostgreSQL:")
        for table_name, count in copied.items():
            print(f"  {table_name}: {count} rows")
        return 0
    finally:
        source.dispose()
        target.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
