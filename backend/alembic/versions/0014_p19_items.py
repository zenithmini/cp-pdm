"""P19：料號主檔、ERP 同步事件、外購件單位

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-11 20:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('number', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('spec', sa.String(length=255), nullable=False),
        sa.Column('material', sa.String(length=100), nullable=False),
        sa.Column('unit', sa.String(length=16), nullable=False),
        sa.Column('category', sa.String(length=100), nullable=False),
        sa.Column('weight', sa.Float(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('status', sa.Enum('draft', 'active', 'inactive', name='itemstatus', native_enum=False, length=32), nullable=False),
        sa.Column('released_revision', sa.String(length=8), nullable=False),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_items_number'), 'items', ['number'], unique=True)
    op.create_index(op.f('ix_items_name'), 'items', ['name'], unique=False)
    op.create_index(op.f('ix_items_status'), 'items', ['status'], unique=False)

    op.create_table(
        'erp_outbox',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('entity_type', sa.String(length=16), nullable=False),
        sa.Column('entity_id', sa.Integer(), nullable=False),
        sa.Column('number', sa.String(length=40), nullable=False),
        sa.Column('event', sa.String(length=32), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('push_status', sa.String(length=16), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=False),
        sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('acked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ack_status', sa.String(length=16), nullable=False),
        sa.Column('ack_message', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_erp_outbox_number'), 'erp_outbox', ['number'], unique=False)
    op.create_index(op.f('ix_erp_outbox_push_status'), 'erp_outbox', ['push_status'], unique=False)

    with op.batch_alter_table('purchased_parts') as batch:
        batch.add_column(sa.Column('unit', sa.String(length=16), nullable=False, server_default='PCS'))


def downgrade() -> None:
    with op.batch_alter_table('purchased_parts') as batch:
        batch.drop_column('unit')
    op.drop_index(op.f('ix_erp_outbox_push_status'), table_name='erp_outbox')
    op.drop_index(op.f('ix_erp_outbox_number'), table_name='erp_outbox')
    op.drop_table('erp_outbox')
    op.drop_index(op.f('ix_items_status'), table_name='items')
    op.drop_index(op.f('ix_items_name'), table_name='items')
    op.drop_index(op.f('ix_items_number'), table_name='items')
    op.drop_table('items')
