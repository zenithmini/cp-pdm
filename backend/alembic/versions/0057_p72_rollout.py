"""P72 全面上線：其他機種匯入計畫、NAS 唯讀檢查、主管線上簽核。

Revision ID: 0057
Revises: 0056
"""

import sqlalchemy as sa

from alembic import op

revision = '0057'
down_revision = '0056'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'import_plans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('source_path', sa.String(500), nullable=False, server_default=''),
        sa.Column('est_files', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('due_on', sa.Date(), nullable=True),
        sa.Column('batch_id', sa.Integer(), sa.ForeignKey('import_batches.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_import_plans_owner_id', 'import_plans', ['owner_id'])
    op.create_table(
        'rollout_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('key', sa.String(40), nullable=False, unique=True),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'nas_scans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('scanned_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('cutover', sa.Date(), nullable=True),
        sa.Column('files', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('new_files', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('folders', sa.JSON(), nullable=False),
        sa.Column('samples', sa.JSON(), nullable=False),
        sa.Column('truncated', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('trigger', sa.String(10), nullable=False, server_default='manual'),
    )
    op.create_index('ix_nas_scans_scanned_at', 'nas_scans', ['scanned_at'])
    op.create_table(
        'go_live_signoffs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('go_live_on', sa.Date(), nullable=True),
        sa.Column('status', sa.String(10), nullable=False, server_default='open'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('report_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_go_live_signoffs_status', 'go_live_signoffs', ['status'])
    op.create_table(
        'go_live_signatures',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('signoff_id', sa.Integer(), sa.ForeignKey('go_live_signoffs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('role_label', sa.String(100), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
        sa.Column('comment', sa.Text(), nullable=False, server_default=''),
        sa.Column('signed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
    )
    op.create_index('ix_go_live_signatures_signoff_id', 'go_live_signatures', ['signoff_id'])
    op.create_index('ix_go_live_signatures_user_id', 'go_live_signatures', ['user_id'])


def downgrade() -> None:
    op.drop_table('go_live_signatures')
    op.drop_table('go_live_signoffs')
    op.drop_table('nas_scans')
    op.drop_table('rollout_settings')
    op.drop_table('import_plans')
