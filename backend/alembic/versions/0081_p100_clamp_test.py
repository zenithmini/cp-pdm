"""P100 夾緊與剎車扭矩測試紀錄：機種夾緊器規格、機台測試單與各夾緊器量測。

Revision ID: 0081
Revises: 0080
"""

import sqlalchemy as sa

from alembic import op

revision = '0081'
down_revision = '0080'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'clamp_specs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('clampers', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'clamp_tests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(length=20), nullable=False, unique=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('kind', sa.String(length=12), nullable=False, server_default='ship'),
        sa.Column('assembly_record_id', sa.Integer(), sa.ForeignKey('assembly_records.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('assembly_step_seq', sa.Integer(), nullable=True),
        sa.Column('assembly_check_key', sa.String(length=40), nullable=True),
        sa.Column('service_order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('spec_snapshot', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False, server_default='open'),
        sa.Column('result', sa.String(length=12), nullable=False, server_default=''),
        sa.Column('deviation_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('accepted_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'clamp_test_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('test_id', sa.Integer(), sa.ForeignKey('clamp_tests.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('clamper_key', sa.String(length=40), nullable=False),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.Column('results', sa.JSON(), nullable=True),
        sa.Column('judge', sa.String(length=12), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('photo_key', sa.String(length=200), nullable=True),
        sa.Column('by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('test_id', 'clamper_key', name='uq_clamp_test_items_key'),
    )


def downgrade() -> None:
    op.drop_table('clamp_test_items')
    op.drop_table('clamp_tests')
    op.drop_table('clamp_specs')
