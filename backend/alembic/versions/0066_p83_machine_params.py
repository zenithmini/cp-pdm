"""P83 控制器參數與精度補償：機種參數範本、範本項目、機台參數版本。

Revision ID: 0066
Revises: 0065
"""

import sqlalchemy as sa

from alembic import op

revision = '0066'
down_revision = '0065'
branch_labels = None
depends_on = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


def upgrade() -> None:
    op.create_table(
        'param_templates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('controller', sa.String(12), nullable=False, server_default='fanuc'),
        sa.Column('controller_model', sa.String(60), nullable=False, server_default=''),
        sa.Column('name', sa.String(200), nullable=False, server_default=''),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('updated_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('model_document_id', 'controller', name='uq_param_templates_model_controller'),
    )
    op.create_table(
        'param_template_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('template_id', sa.Integer(), sa.ForeignKey('param_templates.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('param_no', sa.String(80), nullable=False, server_default=''),
        sa.Column('axis', sa.String(16), nullable=False, server_default=''),
        sa.Column('name', sa.String(200), nullable=False, server_default=''),
        sa.Column('value', sa.String(200), nullable=False, server_default=''),
        sa.Column('min_value', sa.Float(), nullable=True),
        sa.Column('max_value', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(16), nullable=False, server_default=''),
        sa.Column('critical', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
    )
    op.create_table(
        'machine_param_sets',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('controller', sa.String(12), nullable=False, server_default='fanuc'),
        sa.Column('source', sa.String(12), nullable=False, server_default='manual'),
        sa.Column('reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('service_order_id', sa.Integer(), sa.ForeignKey('service_orders.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('phase', sa.String(8), nullable=False, server_default=''),
        sa.Column('restored_from', sa.Integer(), nullable=True),
        sa.Column('file_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('file_name', sa.String(255), nullable=False, server_default=''),
        sa.Column('file_sha', sa.String(64), nullable=False, server_default=''),
        sa.Column('file_size', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('params', sa.JSON(), nullable=False),
        sa.Column('comp', sa.JSON(), nullable=False),
        sa.Column('warnings', sa.JSON(), nullable=False),
        sa.Column('template_id', sa.Integer(), sa.ForeignKey('param_templates.id', ondelete='SET NULL'), nullable=True),
        sa.Column('template_rev', sa.Integer(), nullable=True),
        sa.Column('deviation_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('critical_count', sa.Integer(), nullable=False, server_default='0'),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('machine_id', 'version', name='uq_machine_param_sets_machine_version'),
    )


def downgrade() -> None:
    op.drop_table('machine_param_sets')
    op.drop_table('param_template_items')
    op.drop_table('param_templates')
