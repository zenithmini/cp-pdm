"""P66 上線驗證：上線驗收項目與結果。

Revision ID: 0052
Revises: 0051
"""

import sqlalchemy as sa

from alembic import op

revision = '0052'
down_revision = '0051'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'go_live_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(60), nullable=False, unique=True),
        sa.Column('stage', sa.String(20), nullable=False, server_default='pilot'),
        sa.Column('module', sa.String(40), nullable=False, server_default=''),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('steps', sa.Text(), nullable=False, server_default=''),
        sa.Column('expected', sa.Text(), nullable=False, server_default=''),
        sa.Column('kind', sa.String(10), nullable=False, server_default='manual'),
        sa.Column('required', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('system', sa.String(10), nullable=False, server_default=''),
        sa.Column('assignee_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_go_live_items_stage', 'go_live_items', ['stage'])
    op.create_table(
        'go_live_results',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('item_id', sa.Integer(), sa.ForeignKey('go_live_items.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('source', sa.String(10), nullable=False, server_default='manual'),
        sa.Column('attachment_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('attachment_name', sa.String(255), nullable=False, server_default=''),
        sa.Column('attachment_type', sa.String(100), nullable=False, server_default=''),
        sa.Column('tester_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_go_live_results_item_id', 'go_live_results', ['item_id'])


def downgrade() -> None:
    op.drop_table('go_live_results')
    op.drop_table('go_live_items')
