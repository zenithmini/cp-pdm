"""P46：外購件停產與替代料

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-27 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0039'
down_revision = '0038'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('purchased_parts') as b:
        b.add_column(sa.Column('lifecycle', sa.String(16), nullable=False, server_default='active'))
        b.add_column(sa.Column('eol_notice_date', sa.Date(), nullable=True))
        b.add_column(sa.Column('last_buy_date', sa.Date(), nullable=True))
        b.add_column(sa.Column('obsolete_date', sa.Date(), nullable=True))
        b.add_column(sa.Column('lifecycle_source', sa.String(100), nullable=False, server_default=''))
        b.add_column(sa.Column('lifecycle_note', sa.Text(), nullable=False, server_default=''))
        b.add_column(sa.Column('lifecycle_updated_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_purchased_parts_lifecycle', 'purchased_parts', ['lifecycle'])
    op.create_index('ix_purchased_parts_last_buy_date', 'purchased_parts', ['last_buy_date'])
    # 既有的停產料號轉成「已停產」
    op.execute("UPDATE purchased_parts SET lifecycle = 'obsolete' WHERE status = 'discontinued'")

    op.create_table(
        'part_alternates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('alt_part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('compatibility', sa.String(16), nullable=False, server_default='verify'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('verified_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('part_id', 'alt_part_id'),
    )
    op.create_index('ix_part_alternates_part_id', 'part_alternates', ['part_id'])
    op.create_index('ix_part_alternates_alt_part_id', 'part_alternates', ['alt_part_id'])

    op.create_table(
        'eol_cases',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False, server_default=''),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),
        sa.Column('decision', sa.String(16), nullable=False, server_default=''),
        sa.Column('alt_part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('last_buy_qty', sa.Float(), nullable=True),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('reminded_stage', sa.String(16), nullable=False, server_default=''),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_eol_cases_number', 'eol_cases', ['number'])
    op.create_index('ix_eol_cases_part_id', 'eol_cases', ['part_id'])
    op.create_index('ix_eol_cases_status', 'eol_cases', ['status'])
    op.create_index('ix_eol_cases_owner_id', 'eol_cases', ['owner_id'])
    op.create_index('ix_eol_cases_due_date', 'eol_cases', ['due_date'])

    op.create_table(
        'eol_case_ecns',
        sa.Column('case_id', sa.Integer(), sa.ForeignKey('eol_cases.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('ecn_id', sa.Integer(), sa.ForeignKey('change_notices.id', ondelete='CASCADE'), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table('eol_case_ecns')
    for name in ('due_date', 'owner_id', 'status', 'part_id', 'number'):
        op.drop_index(f'ix_eol_cases_{name}', table_name='eol_cases')
    op.drop_table('eol_cases')
    op.drop_index('ix_part_alternates_alt_part_id', table_name='part_alternates')
    op.drop_index('ix_part_alternates_part_id', table_name='part_alternates')
    op.drop_table('part_alternates')
    op.drop_index('ix_purchased_parts_last_buy_date', table_name='purchased_parts')
    op.drop_index('ix_purchased_parts_lifecycle', table_name='purchased_parts')
    with op.batch_alter_table('purchased_parts') as b:
        for col in ('lifecycle_updated_at', 'lifecycle_note', 'lifecycle_source', 'obsolete_date', 'last_buy_date',
                    'eol_notice_date', 'lifecycle'):
            b.drop_column(col)
