"""P79 量具與治具管理：量具主檔、履歷（校正、點檢、借還）、使用紀錄；檢驗項目與組裝紀錄量測項加量具。

Revision ID: 0063
Revises: 0062
"""

import sqlalchemy as sa

from alembic import op

revision = '0063'
down_revision = '0062'
branch_labels = None
depends_on = None


def _user(name: str, index: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=index)


def upgrade() -> None:
    op.create_table(
        'gauges',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, unique=True, index=True),
        sa.Column('kind', sa.String(16), nullable=False, server_default='gauge', index=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('spec', sa.String(200), nullable=False, server_default=''),
        sa.Column('maker', sa.String(100), nullable=False, server_default=''),
        sa.Column('model_no', sa.String(100), nullable=False, server_default=''),
        sa.Column('serial_no', sa.String(100), nullable=False, server_default=''),
        sa.Column('location', sa.String(100), nullable=False, server_default=''),
        _user('owner_id', True),
        sa.Column('status', sa.String(16), nullable=False, server_default='active', index=True),
        sa.Column('status_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('cal_type', sa.String(16), nullable=False, server_default='external'),
        sa.Column('cal_interval_days', sa.Integer(), nullable=True),
        sa.Column('last_cal_on', sa.Date(), nullable=True),
        sa.Column('next_due_on', sa.Date(), nullable=True, index=True),
        sa.Column('cal_result', sa.String(8), nullable=False, server_default=''),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('revision', sa.String(16), nullable=False, server_default=''),
        sa.Column('check_interval_days', sa.Integer(), nullable=True),
        sa.Column('last_check_on', sa.Date(), nullable=True),
        sa.Column('next_check_due_on', sa.Date(), nullable=True, index=True),
        sa.Column('needs_review', sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column('review_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('is_standard', sa.Boolean(), nullable=False, server_default=sa.false()),
        _user('borrowed_by_id', True),
        sa.Column('borrowed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('due_back_on', sa.Date(), nullable=True),
        sa.Column('borrow_note', sa.String(255), nullable=False, server_default=''),
        sa.Column('overdue_notified_on', sa.Date(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=False, server_default=''),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'gauge_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('gauge_id', sa.Integer(), sa.ForeignKey('gauges.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('kind', sa.String(16), nullable=False, index=True),
        sa.Column('on_date', sa.Date(), nullable=False),
        sa.Column('result', sa.String(8), nullable=False, server_default=''),
        sa.Column('cal_type', sa.String(16), nullable=False, server_default=''),
        sa.Column('vendor_id', sa.Integer(), sa.ForeignKey('vendors.id', ondelete='SET NULL'), nullable=True),
        sa.Column('cert_no', sa.String(64), nullable=False, server_default=''),
        sa.Column('cert_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('cert_name', sa.String(255), nullable=False, server_default=''),
        sa.Column('cost', sa.Float(), nullable=True),
        sa.Column('points', sa.JSON(), nullable=False),
        sa.Column('standard_ids', sa.JSON(), nullable=False),
        sa.Column('photo_key', sa.String(255), nullable=False, server_default=''),
        _user('user_id'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'gauge_uses',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('gauge_id', sa.Integer(), sa.ForeignKey('gauges.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('ref_type', sa.String(24), nullable=False),
        sa.Column('ref_id', sa.Integer(), nullable=False),
        sa.Column('record_type', sa.String(24), nullable=False, server_default=''),
        sa.Column('record_id', sa.Integer(), nullable=True),
        sa.Column('record_label', sa.String(200), nullable=False, server_default=''),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('used_on', sa.Date(), nullable=False, index=True),
        sa.Column('status_at_use', sa.String(16), nullable=False, server_default='valid'),
        sa.Column('override_reason', sa.Text(), nullable=False, server_default=''),
        _user('by_id'),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('gauge_id', 'ref_type', 'ref_id', name='uq_gauge_use_ref'),
    )
    for table in ('inspection_items', 'assembly_entries'):
        with op.batch_alter_table(table) as b:
            b.add_column(sa.Column('gauge_id', sa.Integer(), sa.ForeignKey('gauges.id', ondelete='SET NULL', name=f'fk_{table}_gauge_id'),
                                   nullable=True))
            b.create_index(f'ix_{table}_gauge_id', ['gauge_id'])


def downgrade() -> None:
    for table in ('assembly_entries', 'inspection_items'):
        with op.batch_alter_table(table) as b:
            b.drop_index(f'ix_{table}_gauge_id')
            b.drop_constraint(f'fk_{table}_gauge_id', type_='foreignkey')
            b.drop_column('gauge_id')
    op.drop_table('gauge_uses')
    op.drop_table('gauge_events')
    op.drop_table('gauges')
