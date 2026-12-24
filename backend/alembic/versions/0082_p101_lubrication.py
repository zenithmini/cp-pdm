"""P101 潤滑與油品管理：油品主檔、機種潤滑點、機台加注／換油／回廠檢查紀錄。

Revision ID: 0082
Revises: 0081
"""

import sqlalchemy as sa

from alembic import op

revision = '0082'
down_revision = '0081'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'lube_oils',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(length=40), nullable=False, unique=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('category', sa.String(length=12), nullable=False, server_default='oil'),
        sa.Column('vg', sa.Float(), nullable=True),
        sa.Column('nlgi', sa.String(length=8), nullable=False, server_default=''),
        sa.Column('base', sa.String(length=12), nullable=False, server_default='mineral'),
        sa.Column('nu40', sa.Float(), nullable=True),
        sa.Column('nu100', sa.Float(), nullable=True),
        sa.Column('maker', sa.String(length=80), nullable=False, server_default=''),
        sa.Column('model', sa.String(length=80), nullable=False, server_default=''),
        sa.Column('alternates', sa.JSON(), nullable=True),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'lube_specs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('points', sa.JSON(), nullable=True),
        sa.Column('hours_per_day', sa.Float(), nullable=False, server_default='16'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'lube_records',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(length=20), nullable=False, unique=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('kind', sa.String(length=12), nullable=False, server_default='ship'),
        sa.Column('assembly_record_id', sa.Integer(), sa.ForeignKey('assembly_records.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('assembly_step_seq', sa.Integer(), nullable=True),
        sa.Column('assembly_check_key', sa.String(length=40), nullable=True),
        sa.Column('service_order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('run_hours', sa.Float(), nullable=True),
        sa.Column('done_on', sa.Date(), nullable=True),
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
        'lube_record_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('record_id', sa.Integer(), sa.ForeignKey('lube_records.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('point_key', sa.String(length=40), nullable=False),
        sa.Column('action', sa.String(length=12), nullable=False, server_default='checked'),
        sa.Column('oil_id', sa.Integer(), sa.ForeignKey('lube_oils.id', ondelete='SET NULL'), nullable=True),
        sa.Column('lot', sa.String(length=60), nullable=False, server_default=''),
        sa.Column('qty', sa.Float(), nullable=True),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.Column('results', sa.JSON(), nullable=True),
        sa.Column('judge', sa.String(length=12), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('photo_key', sa.String(length=200), nullable=True),
        sa.Column('by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('record_id', 'point_key', name='uq_lube_record_items_key'),
    )


def downgrade() -> None:
    op.drop_table('lube_record_items')
    op.drop_table('lube_records')
    op.drop_table('lube_specs')
    op.drop_table('lube_oils')
