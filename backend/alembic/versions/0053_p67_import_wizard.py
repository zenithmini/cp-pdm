"""P67 舊圖匯入精靈：匯入批次與檔案。

Revision ID: 0053
Revises: 0052
"""

import sqlalchemy as sa

from alembic import op

revision = '0053'
down_revision = '0052'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'import_batches',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('source', sa.String(10), nullable=False, server_default='mount'),
        sa.Column('source_path', sa.String(500), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('folder_as_project', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('number_regex', sa.String(200), nullable=False, server_default=''),
        sa.Column('released', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('status', sa.String(12), nullable=False, server_default='draft'),
        sa.Column('cancel_requested', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('message', sa.Text(), nullable=False, server_default=''),
        sa.Column('progress', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('total', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('sample_size', sa.Integer(), nullable=False, server_default='20'),
        sa.Column('postprocess', sa.JSON(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_import_batches_status', 'import_batches', ['status'])
    op.create_table(
        'import_rows',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('batch_id', sa.Integer(), sa.ForeignKey('import_batches.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('rel_path', sa.String(1000), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('sha256', sa.String(64), nullable=False, server_default=''),
        sa.Column('staged_key', sa.String(500), nullable=False, server_default=''),
        sa.Column('doc_number', sa.String(64), nullable=False, server_default=''),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('doc_type', sa.String(20), nullable=False, server_default='other'),
        sa.Column('revision', sa.String(8), nullable=False, server_default=''),
        sa.Column('action', sa.String(10), nullable=False, server_default='new'),
        sa.Column('problem', sa.Text(), nullable=False, server_default=''),
        sa.Column('fix_number', sa.String(64), nullable=False, server_default=''),
        sa.Column('fix_title', sa.String(255), nullable=False, server_default=''),
        sa.Column('fix_type', sa.String(20), nullable=False, server_default=''),
        sa.Column('excluded', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
        sa.Column('error', sa.Text(), nullable=False, server_default=''),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('item_match', sa.String(10), nullable=False, server_default='none'),
        sa.Column('create_item', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('sampled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('check_result', sa.String(8), nullable=False, server_default=''),
        sa.Column('check_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('checked_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_import_rows_batch_id', 'import_rows', ['batch_id'])
    op.create_index('ix_import_rows_action', 'import_rows', ['action'])
    op.create_index('ix_import_rows_status', 'import_rows', ['status'])


def downgrade() -> None:
    op.drop_index('ix_import_rows_status', 'import_rows')
    op.drop_index('ix_import_rows_action', 'import_rows')
    op.drop_index('ix_import_rows_batch_id', 'import_rows')
    op.drop_table('import_rows')
    op.drop_index('ix_import_batches_status', 'import_batches')
    op.drop_table('import_batches')
