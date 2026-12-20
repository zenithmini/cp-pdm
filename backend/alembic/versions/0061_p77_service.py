"""P77 機台服務履歷與保固：保固規則、機台保固欄位、服務工單、更換零件、照片；組裝紀錄加精度校正（slot）。

Revision ID: 0061
Revises: 0060
"""

import sqlalchemy as sa

from alembic import op

revision = '0061'
down_revision = '0060'
branch_labels = None
depends_on = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


def upgrade() -> None:
    with op.batch_alter_table('machines') as b:
        b.add_column(sa.Column('accepted_on', sa.Date(), nullable=True))
        b.add_column(sa.Column('warranty_until', sa.Date(), nullable=True))
        b.add_column(sa.Column('warranty_note', sa.Text(), nullable=False, server_default=''))
        b.add_column(sa.Column('warranty_reminded_on', sa.Date(), nullable=True))

    op.create_table(
        'warranty_policies',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('months', sa.Integer(), nullable=False, server_default='12'),
        sa.Column('basis', sa.String(10), nullable=False, server_default='shipped'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('updated_by_id'),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_warranty_policies_model_document_id', 'warranty_policies', ['model_document_id'], unique=True)

    op.create_table(
        'service_orders',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False),
        sa.Column('type', sa.String(12), nullable=False, server_default='repair'),
        sa.Column('status', sa.String(12), nullable=False, server_default='open'),
        sa.Column('field_report_id', sa.Integer(), sa.ForeignKey('field_reports.id', ondelete='SET NULL'), nullable=True),
        sa.Column('reported_on', sa.Date(), nullable=True),
        sa.Column('problem', sa.Text(), nullable=False, server_default=''),
        sa.Column('cause', sa.Text(), nullable=False, server_default=''),
        sa.Column('action', sa.Text(), nullable=False, server_default=''),
        sa.Column('in_warranty', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('warranty_reason', sa.Text(), nullable=False, server_default=''),
        _user('assignee_id'),
        sa.Column('scheduled_on', sa.Date(), nullable=True),
        sa.Column('overdue_notified_on', sa.Date(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        _user('completed_by_id'),
        sa.Column('labor_hours', sa.Float(), nullable=True),
        sa.Column('customer_signer', sa.String(100), nullable=False, server_default=''),
        sa.Column('signature_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('signed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('quote_id', sa.Integer(), sa.ForeignKey('spare_quotes.id', ondelete='SET NULL'), nullable=True),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_service_orders_number', 'service_orders', ['number'], unique=True)
    for c in ('machine_id', 'type', 'status', 'field_report_id', 'assignee_id', 'scheduled_on'):
        op.create_index(f'ix_service_orders_{c}', 'service_orders', [c])

    op.create_table(
        'service_parts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='CASCADE'), nullable=False),
        sa.Column('config_line_id', sa.Integer(), sa.ForeignKey('machine_config_lines.id', ondelete='SET NULL'), nullable=True),
        sa.Column('kind', sa.String(10), nullable=False, server_default='document'),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('old_revision', sa.String(8), nullable=True),
        sa.Column('new_revision', sa.String(8), nullable=True),
        sa.Column('old_part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('old_number', sa.String(64), nullable=False, server_default=''),
        sa.Column('quantity', sa.Float(), nullable=False, server_default='1'),
        sa.Column('chargeable', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('applied', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('retrofit_ids', sa.JSON(), nullable=False),
    )
    for c in ('order_id', 'document_id', 'part_id'):
        op.create_index(f'ix_service_parts_{c}', 'service_parts', [c])

    op.create_table(
        'service_photos',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(255), nullable=False),
        sa.Column('w', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('h', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('caption', sa.String(200), nullable=False, server_default=''),
        _user('by_id'),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_service_photos_order_id', 'service_photos', ['order_id'])

    with op.batch_alter_table('assembly_records') as b:
        b.add_column(sa.Column('service_order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='CASCADE',
                                                                                name='fk_assembly_records_service_order_id'), nullable=True))
        b.add_column(sa.Column('slot', sa.Integer(), nullable=False, server_default='0'))
        b.drop_constraint('uq_assembly_records_machine_doc_kind', type_='unique')
        b.create_unique_constraint('uq_assembly_records_machine_doc_kind_slot', ['machine_id', 'document_id', 'kind', 'slot'])
        b.create_index('ix_assembly_records_service_order_id', ['service_order_id'])


def downgrade() -> None:
    op.execute("DELETE FROM assembly_records WHERE kind = 'calibration' OR slot <> 0")
    with op.batch_alter_table('assembly_records') as b:
        b.drop_index('ix_assembly_records_service_order_id')
        b.drop_constraint('uq_assembly_records_machine_doc_kind_slot', type_='unique')
        b.create_unique_constraint('uq_assembly_records_machine_doc_kind', ['machine_id', 'document_id', 'kind'])
        b.drop_constraint('fk_assembly_records_service_order_id', type_='foreignkey')
        b.drop_column('slot')
        b.drop_column('service_order_id')
    op.drop_table('service_photos')
    op.drop_table('service_parts')
    op.drop_table('service_orders')
    op.drop_table('warranty_policies')
    with op.batch_alter_table('machines') as b:
        b.drop_column('warranty_reminded_on')
        b.drop_column('warranty_note')
        b.drop_column('warranty_until')
        b.drop_column('accepted_on')
