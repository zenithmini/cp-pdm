"""P42：設計規格書與需求追溯

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-15 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0035'
down_revision = '0034'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'requirements',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id'), nullable=False),
        sa.Column('code', sa.String(64), nullable=False, server_default=''),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('category', sa.String(32), nullable=False, server_default='其他'),
        sa.Column('priority', sa.String(16), nullable=False, server_default='must'),
        sa.Column('criterion', sa.String(8), nullable=False, server_default='text'),
        sa.Column('target', sa.Float(), nullable=True),
        sa.Column('lower', sa.Float(), nullable=True),
        sa.Column('upper', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(20), nullable=False, server_default=''),
        sa.Column('source', sa.String(255), nullable=False, server_default=''),
        sa.Column('source_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('history', sa.JSON(), nullable=False),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('approved_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'project_id', 'code', 'category', 'priority', 'owner_id', 'status'):
        op.create_index(f'ix_requirements_{col}', 'requirements', [col])
    op.create_table(
        'requirement_links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('requirement_id', sa.Integer(), sa.ForeignKey('requirements.id', ondelete='CASCADE'), nullable=False),
        sa.Column('target_type', sa.String(16), nullable=False),
        sa.Column('target_id', sa.Integer(), nullable=False),
        sa.Column('result_name', sa.String(100), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('confirmed_revision', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('confirmed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('requirement_id', 'target_type', 'target_id', 'result_name', name='uq_requirement_links'),
    )
    for col in ('requirement_id', 'target_type', 'target_id'):
        op.create_index(f'ix_requirement_links_{col}', 'requirement_links', [col])


def downgrade() -> None:
    op.drop_table('requirement_links')
    op.drop_table('requirements')
