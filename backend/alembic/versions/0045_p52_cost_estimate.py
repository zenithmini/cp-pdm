"""P52：成本估算與報價 BOM（工作中心、加工途程、匯率、成本估算單）

Revision ID: 0045
Revises: 0044
Create Date: 2027-02-24 10:00:00
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0045'
down_revision = '0044'
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)

WORK_CENTERS = [
    ("LATHE", "車床", "machining"),
    ("MILL", "銑床", "machining"),
    ("MC", "CNC 綜合加工", "machining"),
    ("WEDM", "線切割", "machining"),
    ("GRIND", "平面研磨", "machining"),
    ("WELD", "焊接", "machining"),
    ("BEND", "鈑金折彎", "machining"),
    ("ASSY", "鉗工組裝", "assembly"),
]


def upgrade() -> None:
    wc = op.create_table(
        'work_centers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(32), nullable=False),
        sa.Column('name', sa.String(100), nullable=False, server_default=''),
        sa.Column('kind', sa.String(16), nullable=False, server_default='machining'),
        sa.Column('hourly_rate', sa.Float(), nullable=True),
        sa.Column('setup_rate', sa.Float(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    op.create_index('ix_work_centers_code', 'work_centers', ['code'], unique=True)
    now = datetime.now(timezone.utc)
    op.bulk_insert(wc, [
        {"code": c, "name": n, "kind": k, "sort": i, "note": "", "is_active": True, "created_at": now, "updated_at": now}
        for i, (c, n, k) in enumerate(WORK_CENTERS)
    ])

    op.create_table(
        'item_operations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('item_id', sa.Integer(), sa.ForeignKey('items.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='10'),
        sa.Column('work_center_id', sa.Integer(), sa.ForeignKey('work_centers.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('description', sa.String(200), nullable=False, server_default=''),
        sa.Column('setup_min', sa.Float(), nullable=False, server_default='0'),
        sa.Column('cycle_min', sa.Float(), nullable=False, server_default='0'),
        sa.Column('outsourced', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('outsource_price', sa.Float(), nullable=True),
        sa.Column('outsource_currency', sa.String(8), nullable=False, server_default='TWD'),
    )
    op.create_index('ix_item_operations_item_id', 'item_operations', ['item_id'])
    op.create_index('ix_item_operations_work_center_id', 'item_operations', ['work_center_id'])

    op.create_table(
        'exchange_rates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('currency', sa.String(8), nullable=False),
        sa.Column('rate_to_twd', sa.Float(), nullable=False),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', TZ, nullable=False),
    )
    op.create_index('ix_exchange_rates_currency', 'exchange_rates', ['currency'], unique=True)

    op.create_table(
        'cost_estimates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('customer', sa.String(100), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('top_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('option_value_ids', sa.JSON(), nullable=True),
        sa.Column('option_snapshot', sa.JSON(), nullable=True),
        sa.Column('batch_qty', sa.Float(), nullable=False, server_default='1'),
        sa.Column('overhead_pct', sa.Float(), nullable=False, server_default='0'),
        sa.Column('contingency_pct', sa.Float(), nullable=False, server_default='0'),
        sa.Column('margin_pct', sa.Float(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('snapshot', sa.JSON(), nullable=True),
        sa.Column('totals', sa.JSON(), nullable=True),
        sa.Column('frozen_at', TZ, nullable=True),
        sa.Column('copied_from_id', sa.Integer(), sa.ForeignKey('cost_estimates.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('approved_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_at', TZ, nullable=True),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    op.create_index('ix_cost_estimates_number', 'cost_estimates', ['number'], unique=True)
    op.create_index('ix_cost_estimates_customer', 'cost_estimates', ['customer'])
    op.create_index('ix_cost_estimates_project_id', 'cost_estimates', ['project_id'])
    op.create_index('ix_cost_estimates_top_document_id', 'cost_estimates', ['top_document_id'])
    op.create_index('ix_cost_estimates_status', 'cost_estimates', ['status'])

    op.create_table(
        'cost_estimate_adjustments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('estimate_id', sa.Integer(), sa.ForeignKey('cost_estimates.id', ondelete='CASCADE'), nullable=False),
        sa.Column('label', sa.String(100), nullable=False, server_default=''),
        sa.Column('category', sa.String(16), nullable=False, server_default='other'),
        sa.Column('amount', sa.Float(), nullable=False, server_default='0'),
    )
    op.create_index('ix_cost_estimate_adjustments_estimate_id', 'cost_estimate_adjustments', ['estimate_id'])


def downgrade() -> None:
    op.drop_table('cost_estimate_adjustments')
    op.drop_table('cost_estimates')
    op.drop_table('exchange_rates')
    op.drop_table('item_operations')
    op.drop_table('work_centers')
