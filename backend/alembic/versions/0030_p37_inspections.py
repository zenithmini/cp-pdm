"""P37：試作與首件檢驗紀錄

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-13 23:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0030'
down_revision = '0029'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'inspections',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False, server_default='first_article'),
        sa.Column('supplier', sa.String(200), nullable=False, server_default=''),
        sa.Column('lot_no', sa.String(64), nullable=False, server_default=''),
        sa.Column('quantity', sa.Integer(), nullable=True),
        sa.Column('sample_size', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('inspected_on', sa.Date(), nullable=True),
        sa.Column('inspector_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('result', sa.String(16), nullable=False, server_default=''),
        sa.Column('disposition', sa.Text(), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('ecr_id', sa.Integer(), sa.ForeignKey('change_requests.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('completed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'document_id', 'version_id', 'kind', 'supplier', 'inspected_on', 'status', 'result'):
        op.create_index(f'ix_inspections_{col}', 'inspections', [col])
    op.create_table(
        'inspection_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('inspection_id', sa.Integer(), sa.ForeignKey('inspections.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('balloon', sa.String(16), nullable=False, server_default=''),
        sa.Column('characteristic', sa.String(200), nullable=False, server_default=''),
        sa.Column('item_type', sa.String(16), nullable=False, server_default='variable'),
        sa.Column('nominal', sa.Float(), nullable=True),
        sa.Column('upper_tol', sa.Float(), nullable=True),
        sa.Column('lower_tol', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(16), nullable=False, server_default='mm'),
        sa.Column('instrument', sa.String(100), nullable=False, server_default=''),
        sa.Column('values', sa.JSON(), nullable=False),
        sa.Column('note', sa.String(255), nullable=False, server_default=''),
    )
    op.create_index('ix_inspection_items_inspection_id', 'inspection_items', ['inspection_id'])


def downgrade() -> None:
    op.drop_table('inspection_items')
    op.drop_table('inspections')
