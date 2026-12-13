"""P39：圖面發行前逐份自檢表

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-14 14:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0032'
down_revision = '0031'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('checklist_items') as b:
        b.add_column(sa.Column('hint', sa.Text(), nullable=False, server_default=''))
        b.add_column(sa.Column('condition', sa.String(32), nullable=False, server_default=''))
    op.create_table(
        'self_checks',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('completed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('review_request_id', sa.Integer(), sa.ForeignKey('review_requests.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_self_checks_status', 'self_checks', ['status'])
    op.create_table(
        'self_check_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('self_check_id', sa.Integer(), sa.ForeignKey('self_checks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(32), nullable=False, server_default=''),
        sa.Column('checklist_id', sa.Integer(), sa.ForeignKey('checklists.id', ondelete='SET NULL'), nullable=True),
        sa.Column('checklist_item_id', sa.Integer(), sa.ForeignKey('checklist_items.id', ondelete='SET NULL'), nullable=True),
        sa.Column('group', sa.String(100), nullable=False, server_default=''),
        sa.Column('text', sa.Text(), nullable=False, server_default=''),
        sa.Column('hint', sa.Text(), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('result', sa.String(8), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('review_status', sa.String(16), nullable=False, server_default=''),
        sa.Column('review_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('reviewed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('rejected_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('self_check_id', 'checklist_id', 'checklist_item_id'):
        op.create_index(f'ix_self_check_items_{col}', 'self_check_items', [col])


def downgrade() -> None:
    op.drop_table('self_check_items')
    op.drop_table('self_checks')
    with op.batch_alter_table('checklist_items') as b:
        b.drop_column('condition')
        b.drop_column('hint')
