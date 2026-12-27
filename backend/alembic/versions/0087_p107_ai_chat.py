"""P107 AI 助理：對話、段落的搜尋文字、AI 使用紀錄的資料類別。

Revision ID: 0087
Revises: 0086
"""

import sqlalchemy as sa

from alembic import op

revision = '0087'
down_revision = '0086'
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    # 空的由背景工作補（services/ai/index.py 的 refresh），補完之前用原文搜尋
    op.add_column('doc_chunks', sa.Column('search_text', sa.Text(), nullable=False, server_default=''))
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('CREATE INDEX IF NOT EXISTS ix_trgm_doc_chunks_search_text ON doc_chunks USING gin (search_text gin_trgm_ops)')
    op.add_column('ai_requests', sa.Column('data', sa.JSON()))
    op.add_column('ai_requests', sa.Column('cloud', sa.Boolean()))
    op.create_table(
        'ai_conversations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('title', sa.String(100), nullable=False),
        sa.Column('target_type', sa.String(16), nullable=False),
        sa.Column('target_id', sa.Integer()),
        sa.Column('scope', sa.JSON(), nullable=False),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('updated_at', TS, nullable=False),
    )
    op.create_index('ix_ai_conversations_user_id', 'ai_conversations', ['user_id'])
    op.create_index('ix_ai_conversations_updated_at', 'ai_conversations', ['updated_at'])
    op.create_table(
        'ai_turns',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('ai_conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('request_id', sa.String(64), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('prefer', sa.String(8), nullable=False),
        sa.Column('images', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('stage', sa.String(12), nullable=False),
        sa.Column('answer', sa.Text(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('notice', sa.Text(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('cited', sa.JSON(), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('checks', sa.JSON(), nullable=False),
        sa.Column('manual', sa.JSON()),
        sa.Column('provider', sa.String(32), nullable=False),
        sa.Column('model', sa.String(100), nullable=False),
        sa.Column('cloud', sa.Boolean(), nullable=False),
        sa.Column('rating', sa.String(8), nullable=False),
        sa.Column('report_note', sa.Text(), nullable=False),
        sa.Column('reported_at', TS),
        sa.Column('report_done_at', TS),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('beat_at', TS, nullable=False),
        sa.Column('completed_at', TS),
        sa.UniqueConstraint('conversation_id', 'request_id', name='uq_ai_turn_request'),
    )
    for col in ('conversation_id', 'status', 'reported_at'):
        op.create_index(f'ix_ai_turns_{col}', 'ai_turns', [col])


def downgrade() -> None:
    op.drop_table('ai_turns')
    op.drop_table('ai_conversations')
    op.drop_column('ai_requests', 'cloud')
    op.drop_column('ai_requests', 'data')
    op.drop_column('doc_chunks', 'search_text')
