"""P86 知識搜尋語意強化：同義詞、知識向量、收藏、搜尋紀錄。

Revision ID: 0068
Revises: 0067
"""

import sqlalchemy as sa

from alembic import op

revision = '0068'
down_revision = '0067'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'knowledge_synonyms',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('terms', sa.JSON(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'knowledge_vectors',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('type', sa.String(16), nullable=False, index=True),
        sa.Column('ref_id', sa.Integer(), nullable=False),
        sa.Column('model', sa.String(100), nullable=False),
        sa.Column('text_hash', sa.String(40), nullable=False, server_default=''),
        sa.Column('embedding', sa.LargeBinary(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('type', 'ref_id', 'model', name='uq_knowledge_vectors_type_ref_model'),
    )
    op.create_table(
        'knowledge_saved',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('q', sa.String(200), nullable=False),
        sa.Column('types', sa.JSON(), nullable=False),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('shared', sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'knowledge_queries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('q', sa.String(200), nullable=False),
        sa.Column('types', sa.JSON(), nullable=False),
        sa.Column('total', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('semantic', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('clicked_type', sa.String(16), nullable=False, server_default=''),
        sa.Column('clicked_id', sa.Integer(), nullable=True),
        sa.Column('clicked_rank', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table('knowledge_queries')
    op.drop_table('knowledge_saved')
    op.drop_table('knowledge_vectors')
    op.drop_table('knowledge_synonyms')
