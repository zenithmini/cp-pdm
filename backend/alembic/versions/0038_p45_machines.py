"""P45：機台序號履歷

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-20 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0038'
down_revision = '0037'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'machines',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('serial', sa.String(64), nullable=False),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id'), nullable=False),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('customer', sa.String(100), nullable=False, server_default=''),
        sa.Column('order_no', sa.String(64), nullable=False, server_default=''),
        sa.Column('site', sa.String(200), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='building'),
        sa.Column('built_on', sa.Date(), nullable=True),
        sa.Column('shipped_on', sa.Date(), nullable=True),
        sa.Column('config_frozen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('config_as_of', sa.DateTime(timezone=True), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_machines_serial', 'machines', ['serial'], unique=True)
    op.create_index('ix_machines_model_document_id', 'machines', ['model_document_id'])
    op.create_index('ix_machines_project_id', 'machines', ['project_id'])
    op.create_index('ix_machines_customer', 'machines', ['customer'])
    op.create_index('ix_machines_status', 'machines', ['status'])
    op.create_index('ix_machines_shipped_on', 'machines', ['shipped_on'])

    op.create_table(
        'machine_config_lines',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('level', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('path', sa.String(200), nullable=False, server_default=''),
        sa.Column('find_no', sa.String(20), nullable=False, server_default=''),
        sa.Column('kind', sa.String(16), nullable=False, server_default='document'),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('number', sa.String(64), nullable=False, server_default=''),
        sa.Column('name', sa.String(255), nullable=False, server_default=''),
        sa.Column('revision', sa.String(8), nullable=True),
        sa.Column('original_revision', sa.String(8), nullable=True),
        sa.Column('quantity', sa.Float(), nullable=False, server_default='1'),
        sa.Column('total_quantity', sa.Float(), nullable=False, server_default='1'),
        sa.Column('unit', sa.String(16), nullable=False, server_default='PCS'),
        sa.Column('replaced_by_ecn_id', sa.Integer(), sa.ForeignKey('change_notices.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_machine_config_lines_machine_id', 'machine_config_lines', ['machine_id'])
    op.create_index('ix_machine_config_lines_document_id', 'machine_config_lines', ['document_id'])
    op.create_index('ix_machine_config_lines_part_id', 'machine_config_lines', ['part_id'])

    op.create_table(
        'machine_retrofits',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False),
        sa.Column('ecn_item_id', sa.Integer(), sa.ForeignKey('change_notice_items.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('done_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('machine_id', 'ecn_item_id'),
    )
    op.create_index('ix_machine_retrofits_machine_id', 'machine_retrofits', ['machine_id'])
    op.create_index('ix_machine_retrofits_ecn_item_id', 'machine_retrofits', ['ecn_item_id'])
    op.create_index('ix_machine_retrofits_status', 'machine_retrofits', ['status'])

    with op.batch_alter_table('field_reports') as b:
        b.add_column(sa.Column('machine_id', sa.Integer(), nullable=True))
        b.add_column(sa.Column('machine_serial_text', sa.String(64), nullable=False, server_default=''))
        b.create_foreign_key('fk_field_reports_machine_id', 'machines', ['machine_id'], ['id'], ondelete='SET NULL')
        b.create_index('ix_field_reports_machine_id', ['machine_id'])


def downgrade() -> None:
    with op.batch_alter_table('field_reports') as b:
        b.drop_index('ix_field_reports_machine_id')
        b.drop_constraint('fk_field_reports_machine_id', type_='foreignkey')
        b.drop_column('machine_serial_text')
        b.drop_column('machine_id')
    op.drop_table('machine_retrofits')
    op.drop_table('machine_config_lines')
    op.drop_table('machines')
