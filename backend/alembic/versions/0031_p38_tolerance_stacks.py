"""P38：公差疊加分析

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-14 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0031'
down_revision = '0030'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'tolerance_stacks',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('req_lower', sa.Float(), nullable=True),
        sa.Column('req_upper', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(16), nullable=False, server_default='mm'),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('result', sa.String(16), nullable=False, server_default=''),
        sa.Column('confirmed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('confirmed_revision', sa.String(16), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'document_id', 'status', 'result'):
        op.create_index(f'ix_tolerance_stacks_{col}', 'tolerance_stacks', [col])
    op.create_table(
        'tolerance_stack_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('stack_id', sa.Integer(), sa.ForeignKey('tolerance_stacks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('label', sa.String(200), nullable=False, server_default=''),
        sa.Column('balloon', sa.String(16), nullable=False, server_default=''),
        sa.Column('direction', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('nominal', sa.Float(), nullable=True),
        sa.Column('upper_tol', sa.Float(), nullable=False, server_default='0'),
        sa.Column('lower_tol', sa.Float(), nullable=False, server_default='0'),
        sa.Column('note', sa.String(255), nullable=False, server_default=''),
        sa.Column('confirmed_revision', sa.String(16), nullable=True),
    )
    op.create_index('ix_tolerance_stack_items_stack_id', 'tolerance_stack_items', ['stack_id'])
    op.create_index('ix_tolerance_stack_items_document_id', 'tolerance_stack_items', ['document_id'])


def downgrade() -> None:
    op.drop_table('tolerance_stack_items')
    op.drop_table('tolerance_stacks')
