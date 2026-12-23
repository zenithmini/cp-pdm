"""P95 組裝作業指導書強化：步驟 3D 畫面、BOM 零件、螺絲鎖付、模型版次與 AI 草稿。

Revision ID: 0076
Revises: 0075
"""

import sqlalchemy as sa

from alembic import op

revision = '0076'
down_revision = '0075'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('work_instruction_steps') as b:
        b.add_column(sa.Column('view3d', sa.JSON(), nullable=True))
        b.add_column(sa.Column('bom_items', sa.JSON(), nullable=True))
        b.add_column(sa.Column('fasteners', sa.JSON(), nullable=True))
    with op.batch_alter_table('work_instructions') as b:
        b.add_column(sa.Column('model_version_id', sa.Integer(), nullable=True))
        b.create_foreign_key('fk_work_instructions_model_version', 'document_versions', ['model_version_id'], ['id'], ondelete='SET NULL')
    op.create_table(
        'work_instruction_ai_drafts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('wi_id', sa.Integer(), sa.ForeignKey('work_instructions.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(32), nullable=False, server_default=''),
        sa.Column('model', sa.String(100), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft', index=True),
        sa.Column('applied', sa.JSON(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('work_instruction_ai_drafts')
    with op.batch_alter_table('work_instructions') as b:
        b.drop_constraint('fk_work_instructions_model_version', type_='foreignkey')
        b.drop_column('model_version_id')
    with op.batch_alter_table('work_instruction_steps') as b:
        b.drop_column('fasteners')
        b.drop_column('bom_items')
        b.drop_column('view3d')
