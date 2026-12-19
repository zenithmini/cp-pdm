"""P68 試點意見回報：回報、回覆串與附件。

Revision ID: 0054
Revises: 0053
"""

import sqlalchemy as sa

from alembic import op

revision = '0054'
down_revision = '0053'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'feedbacks',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(16), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False, server_default='issue'),
        sa.Column('severity', sa.String(10), nullable=False, server_default='normal'),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('steps', sa.Text(), nullable=False, server_default=''),
        sa.Column('page_url', sa.String(500), nullable=False, server_default=''),
        sa.Column('page_title', sa.String(200), nullable=False, server_default=''),
        sa.Column('client_info', sa.String(500), nullable=False, server_default=''),
        sa.Column('status', sa.String(10), nullable=False, server_default='new'),
        sa.Column('reporter_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('assignee_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('due_on', sa.Date(), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('go_live_item_id', sa.Integer(), sa.ForeignKey('go_live_items.id', ondelete='SET NULL'), nullable=True),
        sa.Column('duplicate_of_id', sa.Integer(), sa.ForeignKey('feedbacks.id', ondelete='SET NULL'), nullable=True),
        sa.Column('resolution', sa.Text(), nullable=False, server_default=''),
        sa.Column('activity_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reporter_seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_feedbacks_number', 'feedbacks', ['number'], unique=True)
    for col in ('severity', 'status', 'reporter_id', 'assignee_id', 'go_live_item_id', 'created_at'):
        op.create_index(f'ix_feedbacks_{col}', 'feedbacks', [col])
    op.create_table(
        'feedback_comments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('feedback_id', sa.Integer(), sa.ForeignKey('feedbacks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('author_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('system', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_feedback_comments_feedback_id', 'feedback_comments', ['feedback_id'])
    op.create_table(
        'feedback_attachments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('feedback_id', sa.Integer(), sa.ForeignKey('feedbacks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('comment_id', sa.Integer(), sa.ForeignKey('feedback_comments.id', ondelete='CASCADE'), nullable=True),
        sa.Column('key', sa.String(255), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('content_type', sa.String(100), nullable=False),
        sa.Column('size', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('auto', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_feedback_attachments_feedback_id', 'feedback_attachments', ['feedback_id'])


def downgrade() -> None:
    op.drop_index('ix_feedback_attachments_feedback_id', 'feedback_attachments')
    op.drop_table('feedback_attachments')
    op.drop_index('ix_feedback_comments_feedback_id', 'feedback_comments')
    op.drop_table('feedback_comments')
    for col in ('severity', 'status', 'reporter_id', 'assignee_id', 'go_live_item_id', 'created_at'):
        op.drop_index(f'ix_feedbacks_{col}', 'feedbacks')
    op.drop_index('ix_feedbacks_number', 'feedbacks')
    op.drop_table('feedbacks')
