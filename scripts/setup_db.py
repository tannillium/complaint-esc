"""Create the database if it is missing, then apply backend/db/schema.sql.

Usage (from the project root):
    uv run python scripts/setup_db.py           # create + apply schema
    uv run python scripts/setup_db.py --reset   # drop everything first (local dev only!)
"""
import argparse
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402

SCHEMA = ROOT / "backend" / "db" / "schema.sql"


def ensure_database(url: str) -> None:
    """Connect to the built-in 'postgres' DB and create ours if needed."""
    params = conninfo_to_dict(url)
    dbname = params["dbname"]
    admin_url = make_conninfo(url, dbname="postgres")
    # CREATE DATABASE cannot run inside a transaction, hence autocommit.
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
        ).fetchone()
        if exists:
            print(f"Database '{dbname}' already exists")
        else:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
            print(f"Created database '{dbname}'")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true",
                        help="drop and recreate all tables (deletes data)")
    args = parser.parse_args()

    url = get_settings().database_url
    ensure_database(url)

    with psycopg.connect(url) as conn:
        if args.reset:
            conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            print("Dropped all tables")
        conn.execute(SCHEMA.read_text())
        print(f"Applied {SCHEMA.relative_to(ROOT)}")
        tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"
        ).fetchall()
        print("Tables:", ", ".join(t[0] for t in tables))


if __name__ == "__main__":
    main()
