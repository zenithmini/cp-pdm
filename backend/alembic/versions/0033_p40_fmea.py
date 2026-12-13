"""P40：DFMEA 設計失效模式與影響分析

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-14 12:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0033'
down_revision = '0032'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'fmeas',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('scope', sa.Text(), nullable=False, server_default=''),
        sa.Column('team', sa.String(255), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('confirmed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('needs_review', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'document_id', 'status', 'needs_review'):
        op.create_index(f'ix_fmeas_{col}', 'fmeas', [col])
    op.create_table(
        'fmea_rows',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('fmea_id', sa.Integer(), sa.ForeignKey('fmeas.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('item', sa.String(255), nullable=False, server_default=''),
        sa.Column('failure_mode', sa.Text(), nullable=False, server_default=''),
        sa.Column('effect', sa.Text(), nullable=False, server_default=''),
        sa.Column('severity', sa.Integer(), nullable=True),
        sa.Column('cause', sa.Text(), nullable=False, server_default=''),
        sa.Column('prevention', sa.Text(), nullable=False, server_default=''),
        sa.Column('occurrence', sa.Integer(), nullable=True),
        sa.Column('detection_ctrl', sa.Text(), nullable=False, server_default=''),
        sa.Column('detection', sa.Integer(), nullable=True),
        sa.Column('ap', sa.String(1), nullable=False, server_default=''),
        sa.Column('rpn', sa.Integer(), nullable=True),
        sa.Column('action', sa.Text(), nullable=False, server_default=''),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('action_status', sa.String(16), nullable=False, server_default=''),
        sa.Column('action_taken', sa.Text(), nullable=False, server_default=''),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('new_severity', sa.Integer(), nullable=True),
        sa.Column('new_occurrence', sa.Integer(), nullable=True),
        sa.Column('new_detection', sa.Integer(), nullable=True),
        sa.Column('new_ap', sa.String(1), nullable=False, server_default=''),
        sa.Column('new_rpn', sa.Integer(), nullable=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('lessons.id', ondelete='SET NULL'), nullable=True),
        sa.Column('inspection_id', sa.Integer(), sa.ForeignKey('inspections.id', ondelete='SET NULL'), nullable=True),
    )
    for col in ('fmea_id', 'ap', 'owner_id', 'action_status', 'document_id'):
        op.create_index(f'ix_fmea_rows_{col}', 'fmea_rows', [col])


def downgrade() -> None:
    op.drop_table('fmea_rows')
    op.drop_table('fmeas')
