"""P91 設計審查 AI 助理：DR 的 AI 審查重點、閘門的 AI 過關檢查、AI 草稿。

Revision ID: 0073
Revises: 0072
"""

import sqlalchemy as sa

from alembic import op

revision = '0073'
down_revision = '0072'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('design_reviews') as b:
        b.add_column(sa.Column('ai_prep', sa.JSON(), nullable=True))
    with op.batch_alter_table('project_gates') as b:
        b.add_column(sa.Column('ai_check', sa.JSON(), nullable=True))
    op.create_table(
        'dr_ai_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('target_type', sa.String(8), nullable=False),
        sa.Column('target_id', sa.Integer(), nullable=False),
        sa.Column('gate_key', sa.String(32), nullable=False, server_default=''),
        sa.Column('kind', sa.String(16), nullable=False),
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
    for col in ('target_type', 'target_id', 'kind', 'status'):
        op.create_index(f'ix_dr_ai_reviews_{col}', 'dr_ai_reviews', [col])


def downgrade() -> None:
    for col in ('target_type', 'target_id', 'kind', 'status'):
        op.drop_index(f'ix_dr_ai_reviews_{col}', 'dr_ai_reviews')
    op.drop_table('dr_ai_reviews')
    with op.batch_alter_table('project_gates') as b:
        b.drop_column('ai_check')
    with op.batch_alter_table('design_reviews') as b:
        b.drop_column('ai_prep')
