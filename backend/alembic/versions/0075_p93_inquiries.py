"""P93 客戶詢價技術評估：詢價單與 AI 評估草稿。

Revision ID: 0075
Revises: 0074
"""

import sqlalchemy as sa

from alembic import op

revision = '0075'
down_revision = '0074'
branch_labels = None
depends_on = None


def _user(name: str):
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


def upgrade() -> None:
    op.create_table(
        'inquiries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False, unique=True, index=True),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('customer', sa.String(200), nullable=False, server_default=''),
        sa.Column('contact', sa.String(200), nullable=False, server_default=''),
        sa.Column('product_type', sa.String(16), nullable=False, server_default='rotary4'),
        sa.Column('application', sa.Text(), nullable=False, server_default=''),
        sa.Column('quantity', sa.Integer(), nullable=True),
        sa.Column('reply_due', sa.Date(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=False, server_default=''),
        sa.Column('document_ids', sa.JSON(), nullable=False),
        sa.Column('items', sa.JSON(), nullable=False),
        _user('assignee_id'),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('evaluation', sa.JSON(), nullable=True),
        sa.Column('history', sa.JSON(), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('replied_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('lost_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('estimate_id', sa.Integer(), sa.ForeignKey('cost_estimates.id', ondelete='SET NULL'), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('customer', 'assignee_id', 'status', 'project_id', 'created_by_id'):
        op.create_index(f'ix_inquiries_{col}', 'inquiries', [col])
    op.create_table(
        'inquiry_ai_drafts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('inquiry_id', sa.Integer(), sa.ForeignKey('inquiries.id', ondelete='CASCADE'), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(32), nullable=False, server_default=''),
        sa.Column('model', sa.String(100), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('applied', sa.JSON(), nullable=True),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_inquiry_ai_drafts_inquiry_id', 'inquiry_ai_drafts', ['inquiry_id'])
    op.create_index('ix_inquiry_ai_drafts_status', 'inquiry_ai_drafts', ['status'])


def downgrade() -> None:
    op.drop_table('inquiry_ai_drafts')
    op.drop_table('inquiries')
