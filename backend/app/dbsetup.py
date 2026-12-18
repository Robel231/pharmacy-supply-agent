"""Create the restricted application role and the dev/test databases (local and CI).

`python -m app.dbsetup` connects with the owner (admin) URL and makes sure that:

- the login role `APP_DB_ROLE` exists, without superuser or BYPASSRLS, so row-level
  security applies to every query the application makes;
- the dev database (from `MIGRATION_DATABASE_URL`) and the test database (from
  `TEST_MIGRATION_DATABASE_URL`) exist.

On a managed Postgres such as Neon, create the role once by hand instead (see
`.env.example`); the migrations grant it the table privileges.
"""

from __future__ import annotations

import argparse
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.config import get_settings


def wait_for_server(admin_url: str, timeout_s: float = 60.0) -> None:
    """Block until Postgres accepts connections: right after `docker compose up -d` a
    fresh volume is still running initdb, and the server restarts once in between."""
    url = make_url(admin_url).set(database="postgres")
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            try:
                with engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                return
            except OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1.0)
    finally:
        engine.dispose()


def ensure_role(admin_url: str, role: str, password: str) -> None:
    # Roles are cluster-wide: use the maintenance DB, since the app DB may not exist yet.
    url = make_url(admin_url).set(database="postgres")
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}
        ).scalar()
        ident = conn.dialect.identifier_preparer.quote(role)
        if not exists:
            # DDL takes no bind parameters: quote the literal (single quotes doubled).
            literal = "'" + password.replace("'", "''") + "'"
            conn.execute(
                text(f"CREATE ROLE {ident} LOGIN PASSWORD {literal} NOSUPERUSER NOBYPASSRLS")
            )
        else:
            conn.execute(text(f"ALTER ROLE {ident} NOSUPERUSER NOBYPASSRLS"))
    engine.dispose()


def ensure_database(admin_url: str, db_name: str) -> bool:
    """Create `db_name` if missing (connecting to the `postgres` maintenance DB)."""
    url = make_url(admin_url).set(database="postgres")
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": db_name}
        ).scalar()
        if not exists:
            ident = conn.dialect.identifier_preparer.quote(db_name)
            conn.execute(text(f"CREATE DATABASE {ident}"))
    engine.dispose()
    return not exists


def reset_schema(admin_url: str, app_role: str) -> None:
    """Drop and recreate the `public` schema (all tables, data and migrations state)."""
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        ident = conn.dialect.identifier_preparer.quote(app_role)
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {ident}"))
    engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-test-db", action="store_true")
    parser.add_argument(
        "--reset", action="store_true", help="drop all tables in the dev database first"
    )
    args = parser.parse_args()
    s = get_settings()
    wait_for_server(s.migration_database_url)
    ensure_role(s.migration_database_url, s.app_db_role, s.app_db_password)
    urls = [s.migration_database_url]
    if not args.skip_test_db:
        urls.append(s.test_migration_database_url)
    for url in urls:
        name = make_url(url).database
        assert name, f"no database name in {url!r}"
        created = ensure_database(url, name)
        print(f"database {name}: {'created' if created else 'exists'}")
    print(f"role {s.app_db_role}: ready")
    if args.reset:
        reset_schema(s.migration_database_url, s.app_db_role)
        print(f"database {make_url(s.migration_database_url).database}: schema reset")


if __name__ == "__main__":
    main()
