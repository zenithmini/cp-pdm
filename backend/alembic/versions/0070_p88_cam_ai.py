"""P88 凸輪案例 AI 經驗彙整：設計檢查重點與 AI 彙整草稿。

Revision ID: 0070
Revises: 0069
"""

import sqlalchemy as sa

from alembic import op

revision = '0070'
down_revision = '0069'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('cam_cases') as b:
        b.add_column(sa.Column('checks', sa.JSON(), nullable=False, server_default='[]'))
    op.create_table(
        'cam_case_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('case_id', sa.Integer(), sa.ForeignKey('cam_cases.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(32), nullable=False, server_default=''),
        sa.Column('model', sa.String(100), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft', index=True),
        sa.Column('applied', sa.JSON(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('cam_case_reviews')
    with op.batch_alter_table('cam_cases') as b:
        b.drop_column('checks')
