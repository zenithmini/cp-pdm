"""P44：ECN 生效點與庫存處置

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-17 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0037'
down_revision = '0036'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('change_notices') as b:
        b.add_column(sa.Column('disposition_done_at', sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table('change_notice_items') as b:
        b.add_column(sa.Column('effectivity', sa.String(16), nullable=False, server_default='immediate'))
        b.add_column(sa.Column('effective_date', sa.Date(), nullable=True))
        b.add_column(sa.Column('effective_serial', sa.String(64), nullable=False, server_default=''))
        b.add_column(sa.Column('effectivity_note', sa.Text(), nullable=False, server_default=''))
        b.add_column(sa.Column('effective_at', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('effectivity_set_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        'ecn_dispositions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ecn_item_id', sa.Integer(), sa.ForeignKey('change_notice_items.id', ondelete='CASCADE'), nullable=False),
        sa.Column('location', sa.String(16), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('qty', sa.Float(), nullable=False, server_default='0'),
        sa.Column('unit_cost', sa.Float(), nullable=True),
        sa.Column('extra_cost', sa.Float(), nullable=True),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('done_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('ecn_item_id', 'owner_id', 'due_date'):
        op.create_index(f'ix_ecn_dispositions_{col}', 'ecn_dispositions', [col])


def downgrade() -> None:
    op.drop_table('ecn_dispositions')
    with op.batch_alter_table('change_notice_items') as b:
        for c in ('effectivity_set_at', 'effective_at', 'effectivity_note', 'effective_serial', 'effective_date', 'effectivity'):
            b.drop_column(c)
    with op.batch_alter_table('change_notices') as b:
        b.drop_column('disposition_done_at')
