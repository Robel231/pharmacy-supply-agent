"""Row-level security DDL, shared by migrations.

Each tenant-owned table gets RLS enabled *and forced* (so even the table owner is
filtered, which matters on hosts like Neon where the app may connect as the owner),
plus one policy comparing `tenant_id` with the transaction-local `app.tenant_id`.
`NULLIF(..., '')` makes an unset or reset setting match nothing instead of erroring.
"""

from __future__ import annotations

import os

TENANT_EXPR = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def rls_statements(table: str, column: str = "tenant_id") -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS tenant_isolation ON {table}",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({column} = {TENANT_EXPR}) WITH CHECK ({column} = {TENANT_EXPR})",
    ]


def grant_statements(role: str | None = None) -> list[str]:
    """Privileges for the restricted application role, if that role exists."""
    role = role or os.environ.get("APP_DB_ROLE", "pharmacy_app")
    return [
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO {role}';
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}';
            EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}';
            EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public
                     GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}';
            EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public
                     GRANT USAGE, SELECT ON SEQUENCES TO {role}';
          END IF;
        END
        $$
        """
    ]
