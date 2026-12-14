"""P47：機台備品清單

Revision ID: 0040
Revises: 0039
Create Date: 2027-01-03 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0040'
down_revision = '0039'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('purchased_parts') as b:
        b.add_column(sa.Column('spare_category', sa.String(16), nullable=False, server_default=''))

    op.create_table(
        'spare_defs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='CASCADE'), nullable=True),
        sa.Column('category', sa.String(16), nullable=False, server_default='wear'),
        sa.Column('qty_mode', sa.String(8), nullable=False, server_default='fixed'),
        sa.Column('qty_value', sa.Float(), nullable=False, server_default='1'),
        sa.Column('interval_months', sa.Integer(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('model_document_id', 'document_id', 'part_id'):
        op.create_index(f'ix_spare_defs_{col}', 'spare_defs', [col])

    op.create_table(
        'spare_quotes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False, server_default=''),
        sa.Column('customer', sa.String(100), nullable=False, server_default=''),
        sa.Column('machine_ids', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('currency', sa.String(8), nullable=False, server_default='TWD'),
        sa.Column('valid_until', sa.Date(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ordered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'customer', 'status'):
        op.create_index(f'ix_spare_quotes_{col}', 'spare_quotes', [col])

    op.create_table(
        'spare_quote_lines',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('quote_id', sa.Integer(), sa.ForeignKey('spare_quotes.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('kind', sa.String(16), nullable=False, server_default='part'),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('number', sa.String(64), nullable=False, server_default=''),
        sa.Column('name', sa.String(255), nullable=False, server_default=''),
        sa.Column('revision', sa.String(8), nullable=False, server_default=''),
        sa.Column('category', sa.String(16), nullable=False, server_default=''),
        sa.Column('quantity', sa.Float(), nullable=False, server_default='1'),
        sa.Column('unit', sa.String(16), nullable=False, server_default='PCS'),
        sa.Column('unit_price', sa.Float(), nullable=True),
        sa.Column('lead_time_days', sa.Integer(), nullable=True),
        sa.Column('lifecycle', sa.String(16), nullable=False, server_default=''),
        sa.Column('machines', sa.String(500), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
    )
    op.create_index('ix_spare_quote_lines_quote_id', 'spare_quote_lines', ['quote_id'])


def downgrade() -> None:
    op.drop_index('ix_spare_quote_lines_quote_id', table_name='spare_quote_lines')
    op.drop_table('spare_quote_lines')
    for col in ('status', 'customer', 'number'):
        op.drop_index(f'ix_spare_quotes_{col}', table_name='spare_quotes')
    op.drop_table('spare_quotes')
    for col in ('part_id', 'document_id', 'model_document_id'):
        op.drop_index(f'ix_spare_defs_{col}', table_name='spare_defs')
    op.drop_table('spare_defs')
    with op.batch_alter_table('purchased_parts') as b:
        b.drop_column('spare_category')
