"""agents, actions, sourcing, mail and jobs; privileged lookups for login and the worker

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18 12:41:56.653917

Adds plan runs, transfer orders, the model response cache, sync cursors and chat
messages; links orders and RFQs to the plan that made them; new tenant settings.

Row-level security hides `users` and `jobs` until a tenant is set, but logging in
(by email) and claiming the next job (across tenants) happen before the tenant is
known. Three small SECURITY DEFINER functions do exactly those lookups. They are
owned by `pharmacy_definer`, a NOLOGIN role with read access to `users` and
`tenants` and read/update on `jobs`, granted through RLS policies that name that
role only. The application role may EXECUTE the functions but cannot become the
role, so it still sees nothing else across tenants.
"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.rls import grant_statements, rls_statements

revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFINER = "pharmacy_definer"
NEW_TENANT_TABLES = ["llm_cache", "plan_runs", "sync_state", "chat_messages", "transfer_orders"]


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False)


def upgrade() -> None:
    op.create_table('llm_cache',
    sa.Column('prompt_hash', sa.String(length=64), nullable=False),
    sa.Column('model', sa.String(length=64), nullable=False),
    sa.Column('purpose', sa.String(length=64), nullable=False),
    sa.Column('response', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    _ts('created_at'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_llm_cache_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_cache')),
    sa.UniqueConstraint('tenant_id', 'prompt_hash', name=op.f('uq_llm_cache_tenant_id_prompt_hash'))
    )
    op.create_index(op.f('ix_llm_cache_tenant_id'), 'llm_cache', ['tenant_id'], unique=False)
    op.create_table('plan_runs',
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('plan_date', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('weekly_budget', sa.BigInteger(), nullable=False),
    sa.Column('committed', sa.BigInteger(), nullable=False),
    sa.Column('budget', sa.BigInteger(), nullable=False),
    sa.Column('spend', sa.BigInteger(), nullable=False),
    sa.Column('needs', sa.BigInteger(), nullable=True),
    sa.Column('protected_sales', sa.BigInteger(), nullable=False),
    sa.Column('protected_margin', sa.BigInteger(), nullable=False),
    sa.Column('objective', sa.BigInteger(), nullable=False),
    sa.Column('solve_seconds', sa.Float(), nullable=False),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('lines', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('transfers', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('deferred', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('curve', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('briefings', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('notes', sa.Text(), nullable=False),
    sa.Column('parent_po_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    _ts('created_at'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_plan_runs_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_plan_runs'))
    )
    op.create_index('ix_plan_runs_tenant_date', 'plan_runs', ['tenant_id', 'plan_date'], unique=False)
    op.create_index(op.f('ix_plan_runs_tenant_id'), 'plan_runs', ['tenant_id'], unique=False)
    op.create_table('sync_state',
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('key', sa.String(length=128), nullable=False),
    sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    _ts('updated_at'),
    _ts('created_at'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_sync_state_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('tenant_id', 'key', name=op.f('pk_sync_state'))
    )
    op.create_table('chat_messages',
    sa.Column('conversation_id', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('tool_calls', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('tokens_in', sa.Integer(), nullable=False),
    sa.Column('tokens_out', sa.Integer(), nullable=False),
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    _ts('created_at'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_chat_messages_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_chat_messages_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_chat_messages'))
    )
    op.create_index('ix_chat_messages_conversation', 'chat_messages', ['tenant_id', 'conversation_id'], unique=False)
    op.create_index(op.f('ix_chat_messages_tenant_id'), 'chat_messages', ['tenant_id'], unique=False)
    op.create_table('transfer_orders',
    sa.Column('reference', sa.String(length=32), nullable=False),
    sa.Column('plan_run_id', sa.BigInteger(), nullable=True),
    sa.Column('from_branch_id', sa.BigInteger(), nullable=False),
    sa.Column('to_branch_id', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.Enum('proposed', 'approved', 'in_transit', 'received', 'cancelled', name='transferstatus', native_enum=False, length=32), nullable=False),
    sa.Column('lines', sa.Integer(), nullable=False),
    sa.Column('units', sa.Integer(), nullable=False),
    sa.Column('value', sa.BigInteger(), nullable=False),
    sa.Column('protected_sales', sa.BigInteger(), nullable=False),
    sa.Column('protected_margin', sa.BigInteger(), nullable=False),
    sa.Column('dropped_lines', sa.Integer(), nullable=False),
    sa.Column('dispatched_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('received_by', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    _ts('created_at'),
    sa.ForeignKeyConstraint(['from_branch_id'], ['branches.id'], name=op.f('fk_transfer_orders_from_branch_id_branches'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['plan_run_id'], ['plan_runs.id'], name=op.f('fk_transfer_orders_plan_run_id_plan_runs'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['received_by'], ['users.id'], name=op.f('fk_transfer_orders_received_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_transfer_orders_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['to_branch_id'], ['branches.id'], name=op.f('fk_transfer_orders_to_branch_id_branches'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_transfer_orders')),
    sa.UniqueConstraint('tenant_id', 'reference', name=op.f('uq_transfer_orders_tenant_id_reference'))
    )
    op.create_index(op.f('ix_transfer_orders_from_branch_id'), 'transfer_orders', ['from_branch_id'], unique=False)
    op.create_index(op.f('ix_transfer_orders_plan_run_id'), 'transfer_orders', ['plan_run_id'], unique=False)
    op.create_index(op.f('ix_transfer_orders_received_by'), 'transfer_orders', ['received_by'], unique=False)
    op.create_index(op.f('ix_transfer_orders_tenant_id'), 'transfer_orders', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_transfer_orders_to_branch_id'), 'transfer_orders', ['to_branch_id'], unique=False)

    op.add_column('llm_calls', sa.Column('ref', sa.String(length=64), server_default='', nullable=False))
    op.create_index(op.f('ix_llm_calls_ref'), 'llm_calls', ['ref'], unique=False)
    op.add_column('mailbox', sa.Column('ref', sa.String(length=64), server_default='', nullable=False))
    op.add_column('mailbox', sa.Column('parsed', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_index(op.f('ix_mailbox_ref'), 'mailbox', ['ref'], unique=False)
    op.add_column('po_lines', sa.Column('quote_id', sa.BigInteger(), nullable=True))
    op.add_column('po_lines', sa.Column('protected_sales', sa.BigInteger(), server_default='0', nullable=False))
    op.add_column('po_lines', sa.Column('protected_margin', sa.BigInteger(), server_default='0', nullable=False))
    op.add_column('po_lines', sa.Column('replanned', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_index(op.f('ix_po_lines_quote_id'), 'po_lines', ['quote_id'], unique=False)
    op.create_foreign_key(op.f('fk_po_lines_quote_id_quotes'), 'po_lines', 'quotes', ['quote_id'], ['id'], ondelete='SET NULL')
    op.add_column('purchase_orders', sa.Column('origin', sa.String(length=16), server_default='plan', nullable=False))
    op.add_column('purchase_orders', sa.Column('plan_run_id', sa.BigInteger(), nullable=True))
    op.add_column('purchase_orders', sa.Column('parent_po_id', sa.BigInteger(), nullable=True))
    op.add_column('purchase_orders', sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('purchase_orders', sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('purchase_orders', sa.Column('last_contact_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f('ix_purchase_orders_parent_po_id'), 'purchase_orders', ['parent_po_id'], unique=False)
    op.create_index(op.f('ix_purchase_orders_plan_run_id'), 'purchase_orders', ['plan_run_id'], unique=False)
    op.create_foreign_key(op.f('fk_purchase_orders_plan_run_id_plan_runs'), 'purchase_orders', 'plan_runs', ['plan_run_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key(op.f('fk_purchase_orders_parent_po_id_purchase_orders'), 'purchase_orders', 'purchase_orders', ['parent_po_id'], ['id'], ondelete='SET NULL')
    op.add_column('rfq_lines', sa.Column('pack_size', sa.Integer(), server_default='1', nullable=False))
    op.add_column('rfq_lines', sa.Column('branch_units', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False))
    op.add_column('rfq_lines', sa.Column('reference_unit_price', sa.BigInteger(), server_default='0', nullable=False))
    op.add_column('rfqs', sa.Column('sourcing_ref', sa.String(length=32), server_default='', nullable=False))
    op.add_column('rfqs', sa.Column('plan_run_id', sa.BigInteger(), nullable=True))
    op.add_column('rfqs', sa.Column('last_contact_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('rfqs', sa.Column('follow_up_count', sa.Integer(), server_default='0', nullable=False))
    op.create_index(op.f('ix_rfqs_plan_run_id'), 'rfqs', ['plan_run_id'], unique=False)
    op.create_index(op.f('ix_rfqs_sourcing_ref'), 'rfqs', ['sourcing_ref'], unique=False)
    op.create_foreign_key(op.f('fk_rfqs_plan_run_id_plan_runs'), 'rfqs', 'plan_runs', ['plan_run_id'], ['id'], ondelete='SET NULL')
    for name, type_, default in [
        ('transfer_min_protected', sa.BigInteger(), '15000'),
        ('transfer_max_lines_per_route', sa.Integer(), '25'),
        ('price_stale_days', sa.Integer(), '45'),
        ('rfq_response_hours', sa.Integer(), '24'),
        ('follow_up_after_hours', sa.Integer(), '24'),
        ('max_follow_ups', sa.Integer(), '2'),
        ('late_grace_days', sa.Integer(), '1'),
        ('mail_from', sa.String(length=254), ''),
    ]:
        op.add_column('tenant_settings', sa.Column(name, type_, server_default=default, nullable=False))
    op.add_column('transfers', sa.Column('transfer_order_id', sa.BigInteger(), nullable=True))
    op.add_column('transfers', sa.Column('protected_sales', sa.BigInteger(), server_default='0', nullable=False))
    op.add_column('transfers', sa.Column('protected_margin', sa.BigInteger(), server_default='0', nullable=False))
    op.create_index(op.f('ix_transfers_transfer_order_id'), 'transfers', ['transfer_order_id'], unique=False)
    op.create_foreign_key(op.f('fk_transfers_transfer_order_id_transfer_orders'), 'transfers', 'transfer_orders', ['transfer_order_id'], ['id'], ondelete='CASCADE')

    for table in NEW_TENANT_TABLES:
        for stmt in rls_statements(table):
            op.execute(stmt)
    for stmt in grant_statements():
        op.execute(stmt)
    _privileged_lookups()


def _privileged_lookups() -> None:
    op.execute(f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{DEFINER}') THEN
            CREATE ROLE {DEFINER} NOLOGIN NOSUPERUSER NOBYPASSRLS;
          END IF;
        END
        $$
    """)
    # The migrating role must be able to hand the functions to the definer role. On a
    # non-superuser owner (Neon) this needs membership; a superuser has it already.
    op.execute(f"""
        DO $$
        BEGIN
          IF NOT pg_has_role(current_user, '{DEFINER}', 'MEMBER') THEN
            EXECUTE format('GRANT {DEFINER} TO %I', current_user);
          END IF;
        END
        $$
    """)
    op.execute(f"GRANT USAGE ON SCHEMA public TO {DEFINER}")
    op.execute(f"GRANT SELECT ON users, tenants TO {DEFINER}")
    op.execute(f"GRANT SELECT, UPDATE ON jobs TO {DEFINER}")
    op.execute(f"CREATE POLICY definer_read ON users FOR SELECT TO {DEFINER} USING (true)")
    op.execute(f"CREATE POLICY definer_read ON tenants FOR SELECT TO {DEFINER} USING (true)")
    op.execute(f"CREATE POLICY definer_claim ON jobs FOR ALL TO {DEFINER} USING (true) WITH CHECK (true)")

    op.execute("""
        CREATE FUNCTION app_auth_lookup(p_email text)
        RETURNS TABLE (user_id bigint, tenant_id uuid, password_hash text, role text,
                       branch_id bigint, is_active boolean, full_name text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT u.id, u.tenant_id, u.password_hash::text, u.role::text, u.branch_id,
                 u.is_active, u.full_name::text
          FROM users u WHERE lower(u.email) = lower(p_email)
        $$
    """)
    op.execute("""
        CREATE FUNCTION app_tenant_ids()
        RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT id FROM tenants ORDER BY created_at, id
        $$
    """)
    # Claim the next due job across all tenants: queued and due, or running with a
    # lock older than the stale limit (its worker died). SKIP LOCKED lets several
    # workers claim in parallel without waiting on each other.
    op.execute("""
        CREATE FUNCTION app_claim_job(p_worker text, p_stale_seconds integer DEFAULT 900)
        RETURNS TABLE (job_id bigint, job_tenant_id uuid)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          UPDATE jobs j
             SET status = 'running', locked_at = now(), locked_by = p_worker,
                 attempts = j.attempts + 1
           WHERE j.id = (
                 SELECT c.id FROM jobs c
                  WHERE (c.status = 'queued' AND c.run_after <= now())
                     OR (c.status = 'running'
                         AND c.locked_at < now() - make_interval(secs => p_stale_seconds))
                  ORDER BY c.run_after, c.id
                  FOR UPDATE SKIP LOCKED
                  LIMIT 1)
          RETURNING j.id, j.tenant_id
        $$
    """)
    for fn in ("app_auth_lookup(text)", "app_tenant_ids()", "app_claim_job(text, integer)"):
        op.execute(f"ALTER FUNCTION {fn} OWNER TO {DEFINER}")
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    app_role = os.environ.get("APP_DB_ROLE", "pharmacy_app")
    op.execute(f"""
        DO $$
        DECLARE r text := '{app_role}';
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION app_auth_lookup(text) TO %I', r);
            EXECUTE format('GRANT EXECUTE ON FUNCTION app_tenant_ids() TO %I', r);
            EXECUTE format('GRANT EXECUTE ON FUNCTION app_claim_job(text, integer) TO %I', r);
          END IF;
        END
        $$
    """)


def downgrade() -> None:
    for fn in ("app_claim_job(text, integer)", "app_tenant_ids()", "app_auth_lookup(text)"):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    op.execute("DROP POLICY IF EXISTS definer_claim ON jobs")
    op.execute("DROP POLICY IF EXISTS definer_read ON tenants")
    op.execute("DROP POLICY IF EXISTS definer_read ON users")
    op.execute(f"REVOKE ALL ON users, tenants, jobs FROM {DEFINER}")
    op.drop_constraint(op.f('fk_transfers_transfer_order_id_transfer_orders'), 'transfers', type_='foreignkey')
    op.drop_index(op.f('ix_transfers_transfer_order_id'), table_name='transfers')
    for col in ('protected_margin', 'protected_sales', 'transfer_order_id'):
        op.drop_column('transfers', col)
    for col in ('mail_from', 'late_grace_days', 'max_follow_ups', 'follow_up_after_hours',
                'rfq_response_hours', 'price_stale_days', 'transfer_max_lines_per_route',
                'transfer_min_protected'):
        op.drop_column('tenant_settings', col)
    op.drop_constraint(op.f('fk_rfqs_plan_run_id_plan_runs'), 'rfqs', type_='foreignkey')
    op.drop_index(op.f('ix_rfqs_sourcing_ref'), table_name='rfqs')
    op.drop_index(op.f('ix_rfqs_plan_run_id'), table_name='rfqs')
    for col in ('follow_up_count', 'last_contact_at', 'plan_run_id', 'sourcing_ref'):
        op.drop_column('rfqs', col)
    for col in ('reference_unit_price', 'branch_units', 'pack_size'):
        op.drop_column('rfq_lines', col)
    op.drop_constraint(op.f('fk_purchase_orders_parent_po_id_purchase_orders'), 'purchase_orders', type_='foreignkey')
    op.drop_constraint(op.f('fk_purchase_orders_plan_run_id_plan_runs'), 'purchase_orders', type_='foreignkey')
    op.drop_index(op.f('ix_purchase_orders_plan_run_id'), table_name='purchase_orders')
    op.drop_index(op.f('ix_purchase_orders_parent_po_id'), table_name='purchase_orders')
    for col in ('last_contact_at', 'confirmed_at', 'approved_at', 'parent_po_id', 'plan_run_id', 'origin'):
        op.drop_column('purchase_orders', col)
    op.drop_constraint(op.f('fk_po_lines_quote_id_quotes'), 'po_lines', type_='foreignkey')
    op.drop_index(op.f('ix_po_lines_quote_id'), table_name='po_lines')
    for col in ('replanned', 'protected_margin', 'protected_sales', 'quote_id'):
        op.drop_column('po_lines', col)
    op.drop_index(op.f('ix_mailbox_ref'), table_name='mailbox')
    op.drop_column('mailbox', 'parsed')
    op.drop_column('mailbox', 'ref')
    op.drop_index(op.f('ix_llm_calls_ref'), table_name='llm_calls')
    op.drop_column('llm_calls', 'ref')
    op.drop_table('transfer_orders')
    op.drop_table('chat_messages')
    op.drop_table('sync_state')
    op.drop_table('plan_runs')
    op.drop_table('llm_cache')
