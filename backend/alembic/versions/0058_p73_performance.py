"""P73 大量資料效能：查詢索引、Postgres trigram 搜尋索引、慢請求紀錄。

另外把 calc_runs.tool 從 16 字放寬到 32 字：spindle_stiffness、torsion_stiffness 有 17 字，
Postgres 會拒絕寫入（sqlite 不檢查長度，所以之前的測試沒發現）。go_live_results.source 同理從 10 放寬到 32
（例行維護寫回上線驗收的來源 maintenance 有 11 字）。

Revision ID: 0058
Revises: 0057
"""

import sqlalchemy as sa

from alembic import op

revision = '0058'
down_revision = '0057'
branch_labels = None
depends_on = None

# (索引名, 表, 欄位)
INDEXES = [
    ('ix_documents_updated_id', 'documents', ['updated_at', 'id']),
    ('ix_document_versions_doc_released', 'document_versions', ['document_id', 'released_at']),
    ('ix_notifications_user_read', 'notifications', ['user_id', 'read_at', 'created_at']),
    ('ix_audit_logs_action_user_created', 'audit_logs', ['action', 'user_id', 'created_at']),
    ('ix_audit_logs_entity', 'audit_logs', ['entity_type', 'entity_id']),
    ('ix_review_steps_status', 'review_steps', ['status', 'request_id']),
    ('ix_erp_outbox_entity', 'erp_outbox', ['entity_type', 'entity_id']),
]

# Postgres 才建立：讓 ILIKE '%關鍵字%' 能用索引（sqlite 沒有 pg_trgm，略過）
TRGM = [
    ('ix_trgm_documents_doc_number', 'documents', 'doc_number'),
    ('ix_trgm_documents_title', 'documents', 'title'),
    ('ix_trgm_documents_description', 'documents', 'description'),
    ('ix_trgm_document_versions_filename', 'document_versions', 'filename'),
    ('ix_trgm_items_number', 'items', 'number'),
    ('ix_trgm_items_name', 'items', 'name'),
    ('ix_trgm_purchased_parts_part_number', 'purchased_parts', 'part_number'),
    ('ix_trgm_purchased_parts_name', 'purchased_parts', 'name'),
    ('ix_trgm_purchased_parts_model_no', 'purchased_parts', 'model_no'),
    ('ix_trgm_purchased_parts_manufacturer', 'purchased_parts', 'manufacturer'),
    ('ix_trgm_version_pages_text', 'version_pages', 'text'),
]


def _pg() -> bool:
    return op.get_bind().dialect.name == 'postgresql'


def upgrade() -> None:
    op.create_table(
        'slow_requests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('method', sa.String(8), nullable=False),
        sa.Column('route', sa.String(255), nullable=False),
        sa.Column('status_code', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('queries', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('db_ms', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    )
    op.create_index('ix_slow_requests_created_at', 'slow_requests', ['created_at'])
    op.create_index('ix_slow_requests_route', 'slow_requests', ['route'])
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols)
    with op.batch_alter_table('calc_runs') as b:
        b.alter_column('tool', type_=sa.String(32), existing_type=sa.String(16), existing_nullable=False)
    with op.batch_alter_table('go_live_results') as b:
        b.alter_column('source', type_=sa.String(32), existing_type=sa.String(10), existing_nullable=False,
                       existing_server_default='manual')
    if _pg():
        op.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
        for name, table, col in TRGM:
            op.execute(f'CREATE INDEX IF NOT EXISTS {name} ON {table} USING gin ({col} gin_trgm_ops)')


def downgrade() -> None:
    if _pg():
        for name, _table, _col in TRGM:
            op.execute(f'DROP INDEX IF EXISTS {name}')
    for name, table, _cols in INDEXES:
        op.drop_index(name, table_name=table)
    # calc_runs.tool、go_live_results.source 保持 32 字：縮回去會讓已存的較長值無法降版
    op.drop_index('ix_slow_requests_route', table_name='slow_requests')
    op.drop_index('ix_slow_requests_created_at', table_name='slow_requests')
    op.drop_table('slow_requests')
