"""P99 滾齒凸輪預壓調整紀錄：機種預壓規格、機台調整紀錄與回合。

Revision ID: 0080
Revises: 0079
"""

import sqlalchemy as sa

from alembic import op

revision = '0080'
down_revision = '0079'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'preload_specs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('geometry', sa.JSON(), nullable=True),
        sa.Column('positions', sa.Integer(), nullable=False, server_default='8'),
        sa.Column('items', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'preload_records',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(length=20), nullable=False, unique=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('kind', sa.String(length=12), nullable=False, server_default='assembly'),
        sa.Column('assembly_record_id', sa.Integer(), sa.ForeignKey('assembly_records.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('assembly_step_seq', sa.Integer(), nullable=True),
        sa.Column('assembly_check_key', sa.String(length=40), nullable=True),
        sa.Column('service_order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('spec_snapshot', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False, server_default='open'),
        sa.Column('final_round', sa.Integer(), nullable=True),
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
        'preload_rounds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('record_id', sa.Integer(), sa.ForeignKey('preload_records.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('ecc_angle', sa.Float(), nullable=True),
        sa.Column('axial_pos', sa.Float(), nullable=True),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.Column('results', sa.JSON(), nullable=True),
        sa.Column('judge', sa.String(length=12), nullable=False, server_default=''),
        sa.Column('suggestion', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('photo_key', sa.String(length=200), nullable=True),
        sa.Column('by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('record_id', 'seq', name='uq_preload_rounds_seq'),
    )


def downgrade() -> None:
    op.drop_table('preload_rounds')
    op.drop_table('preload_records')
    op.drop_table('preload_specs')
