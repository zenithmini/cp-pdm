"""P97 出貨精度檢驗報告：機種精度檢驗範本、機台精度檢驗單與項目。

Revision ID: 0078
Revises: 0077
"""

import sqlalchemy as sa

from alembic import op

revision = '0078'
down_revision = '0077'
branch_labels = None
depends_on = None


def _item_cols():
    return [
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('group', sa.String(length=12), nullable=False, server_default='geometry'),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('method', sa.Text(), nullable=False, server_default=''),
        sa.Column('standard', sa.String(length=100), nullable=False, server_default=''),
        sa.Column('unit', sa.String(length=16), nullable=False, server_default=''),
        sa.Column('kind', sa.String(length=12), nullable=False, server_default='value'),
        sa.Column('spec_max', sa.Float(), nullable=True),
        sa.Column('spec_min', sa.Float(), nullable=True),
        sa.Column('spec_a', sa.Float(), nullable=True),
        sa.Column('spec_r', sa.Float(), nullable=True),
        sa.Column('spec_b', sa.Float(), nullable=True),
        sa.Column('required', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('params', sa.JSON(), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        'precision_templates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('name', sa.String(length=200), nullable=False, server_default=''),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('environment', sa.Text(), nullable=False, server_default=''),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'precision_template_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('template_id', sa.Integer(), sa.ForeignKey('precision_templates.id', ondelete='CASCADE'), nullable=False, index=True),
        *_item_cols(),
    )
    op.create_table(
        'precision_tests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(length=20), nullable=False, unique=True, index=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('template_rev', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=10), nullable=False, server_default='draft', index=True),
        sa.Column('result', sa.String(length=10), nullable=False, server_default=''),
        sa.Column('ambient_temp', sa.Float(), nullable=True),
        sa.Column('tested_on', sa.Date(), nullable=True),
        sa.Column('gauge_ids', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('deviation_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('tested_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('approved_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'precision_test_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('test_id', sa.Integer(), sa.ForeignKey('precision_tests.id', ondelete='CASCADE'), nullable=False, index=True),
        *_item_cols(),
        sa.Column('template_spec', sa.JSON(), nullable=True),
        sa.Column('override_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('na', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.Column('results', sa.JSON(), nullable=True),
        sa.Column('judge', sa.String(length=8), nullable=False, server_default=''),
        sa.Column('photo_key', sa.String(length=255), nullable=False, server_default=''),
        sa.Column('measured_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('measured_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('precision_test_items')
    op.drop_table('precision_tests')
    op.drop_table('precision_template_items')
    op.drop_table('precision_templates')
