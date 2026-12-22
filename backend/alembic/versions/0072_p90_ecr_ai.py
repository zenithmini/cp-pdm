"""P90 設計變更影響 AI 分析：ECR 的 AI 摘要與變更檢查清單、AI 分析草稿。

Revision ID: 0072
Revises: 0071
"""

import sqlalchemy as sa

from alembic import op

revision = '0072'
down_revision = '0071'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('change_requests') as b:
        b.add_column(sa.Column('ai_summary', sa.JSON(), nullable=True))
        b.add_column(sa.Column('checklist', sa.JSON(), nullable=True))
    op.create_table(
        'ecr_ai_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ecr_id', sa.Integer(), sa.ForeignKey('change_requests.id', ondelete='CASCADE'), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('candidates', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(32), nullable=False, server_default=''),
        sa.Column('model', sa.String(100), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('applied', sa.JSON(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_ecr_ai_reviews_ecr_id', 'ecr_ai_reviews', ['ecr_id'])
    op.create_index('ix_ecr_ai_reviews_status', 'ecr_ai_reviews', ['status'])


def downgrade() -> None:
    op.drop_index('ix_ecr_ai_reviews_status', 'ecr_ai_reviews')
    op.drop_index('ix_ecr_ai_reviews_ecr_id', 'ecr_ai_reviews')
    op.drop_table('ecr_ai_reviews')
    with op.batch_alter_table('change_requests') as b:
        b.drop_column('checklist')
        b.drop_column('ai_summary')
