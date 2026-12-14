"""P49：相似零件搜尋（零件族與參數）

Revision ID: 0042
Revises: 0041
Create Date: 2027-01-20 10:00:00
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0042'
down_revision = '0041'
branch_labels = None
depends_on = None


def _n(key, label, bbox=None, required=False, unit="mm"):
    return {"key": key, "label": label, "unit": unit, "type": "number", "required": required, "bbox": bbox}


def _s(key, label, options):
    return {"key": key, "label": label, "unit": "", "type": "select", "required": False, "bbox": None, "options": options}


SEED = [
    ("SHAFT", "軸", "軸,心軸,主軸,傳動軸,惰輪軸,軸心", [
        _n("D", "外徑", 1, True), _n("L", "長度", 0, True), _s("KEY", "鍵槽", ["無", "單鍵槽", "雙鍵槽"])]),
    ("BUSH", "軸套", "軸套,襯套,套筒,間隔環,隔套", [
        _n("D", "外徑", 0, True), _n("d", "內徑", None, True), _n("L", "長度", 2)]),
    ("FLANGE", "法蘭", "法蘭,凸緣,端蓋,軸承蓋", [
        _n("D", "外徑", 0, True), _n("T", "厚度", 2), _n("PCD", "孔節圓"), _n("N", "孔數", unit="個")]),
    ("PLATE", "平板", "板,蓋板,底板,墊板,固定板,側板", [
        _n("L", "長", 0, True), _n("W", "寬", 1, True), _n("T", "厚", 2, True)]),
    ("BRACKET", "支架", "支架,托架,固定座,安裝座,座", [
        _n("L", "長", 0), _n("W", "寬", 1), _n("H", "高", 2)]),
    ("GEAR", "齒輪", "齒輪,正齒輪,斜齒輪", [
        _n("M", "模數", unit=""), _n("Z", "齒數", unit="齒"), _n("D", "外徑", 0), _n("B", "齒寬", 2)]),
    ("PULLEY", "皮帶輪", "皮帶輪,同步輪,鏈輪,滑輪", [
        _n("D", "外徑", 0, True), _n("B", "寬度", 2), _n("BORE", "軸孔")]),
]


def upgrade() -> None:
    t = op.create_table(
        'item_families',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(32), nullable=False, unique=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('keywords', sa.String(255), nullable=False, server_default=''),
        sa.Column('fields', sa.JSON(), nullable=True),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    with op.batch_alter_table('items') as b:
        b.add_column(sa.Column('family_id', sa.Integer(), nullable=True))
        b.add_column(sa.Column('params', sa.JSON(), nullable=True))
        b.create_foreign_key('fk_items_family_id', 'item_families', ['family_id'], ['id'], ondelete='SET NULL')
        b.create_index('ix_items_family_id', ['family_id'])
    now = datetime.now(timezone.utc)
    op.bulk_insert(t, [
        {"code": c, "name": n, "description": "", "keywords": k, "fields": f, "seq": i, "active": True, "created_at": now}
        for i, (c, n, k, f) in enumerate(SEED)
    ])


def downgrade() -> None:
    with op.batch_alter_table('items') as b:
        b.drop_index('ix_items_family_id')
        b.drop_constraint('fk_items_family_id', type_='foreignkey')
        b.drop_column('params')
        b.drop_column('family_id')
    op.drop_table('item_families')
