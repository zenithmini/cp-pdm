"""P33：材料主檔、熱處理與表面處理、料號估價欄位、外購件重量

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-13 16:00:00
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0027'
down_revision = '0026'
branch_labels = None
depends_on = None

# 代號、名稱、分類、密度 g/cm³、標準
MATERIALS = [
    ("SS400", "一般結構用軋鋼", "碳鋼", 7.85, "JIS G3101"),
    ("S45C", "機械構造用碳鋼", "碳鋼", 7.85, "JIS G4051"),
    ("SCM440", "鉻鉬合金鋼", "合金鋼", 7.85, "JIS G4053"),
    ("SKD11", "冷作模具鋼", "合金鋼", 7.70, "JIS G4404"),
    ("SUS304", "沃斯田鐵系不鏽鋼", "不鏽鋼", 7.93, "JIS G4303"),
    ("SUS316", "含鉬不鏽鋼", "不鏽鋼", 7.98, "JIS G4303"),
    ("A6061", "鋁合金 6061", "鋁合金", 2.70, "JIS H4000"),
    ("A5052", "鋁合金 5052", "鋁合金", 2.68, "JIS H4000"),
    ("A7075", "鋁合金 7075", "鋁合金", 2.81, "JIS H4000"),
    ("C3604", "快削黃銅", "銅合金", 8.50, "JIS H3250"),
    ("POM", "聚甲醛（賽鋼）", "塑膠", 1.41, ""),
    ("MC 尼龍", "澆鑄尼龍", "塑膠", 1.16, ""),
]
HEAT = ["調質", "高週波淬火", "滲碳淬火", "氮化", "真空淬火"]
SURFACE = ["鍍鋅", "無電解鍍鎳", "發黑", "硬鉻", "陽極處理", "硬質陽極", "烤漆", "噴砂"]


def upgrade() -> None:
    now = datetime.now(timezone.utc)
    materials = op.create_table(
        'materials',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(40), nullable=False),
        sa.Column('name', sa.String(100), nullable=False, server_default=''),
        sa.Column('category', sa.String(40), nullable=False, server_default=''),
        sa.Column('density', sa.Float(), nullable=False),
        sa.Column('standard', sa.String(100), nullable=False, server_default=''),
        sa.Column('price_per_kg', sa.Float(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_materials_code', 'materials', ['code'], unique=True)
    options = op.create_table(
        'process_options',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('price_per_kg', sa.Float(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('kind', 'name'),
    )
    op.create_index('ix_process_options_kind', 'process_options', ['kind'])
    op.bulk_insert(materials, [
        {"code": c, "name": n, "category": cat, "density": d, "standard": std, "note": "", "is_active": True,
         "created_at": now, "updated_at": now}
        for c, n, cat, d, std in MATERIALS
    ])
    rows = [("heat", n, i) for i, n in enumerate(HEAT)] + [("surface", n, i) for i, n in enumerate(SURFACE)]
    op.bulk_insert(options, [
        {"kind": k, "name": n, "sort": s, "note": "", "is_active": True, "created_at": now, "updated_at": now} for k, n, s in rows
    ])

    with op.batch_alter_table('items') as b:
        b.add_column(sa.Column('material_id', sa.Integer(), nullable=True))
        b.add_column(sa.Column('heat_treatment', sa.String(100), nullable=False, server_default=''))
        b.add_column(sa.Column('surface_treatment', sa.String(100), nullable=False, server_default=''))
        b.add_column(sa.Column('unit_cost', sa.Float(), nullable=True))
        b.create_foreign_key('fk_items_material_id', 'materials', ['material_id'], ['id'], ondelete='SET NULL')
        b.create_index('ix_items_material_id', ['material_id'])
    with op.batch_alter_table('purchased_parts') as b:
        b.add_column(sa.Column('weight', sa.Float(), nullable=True))

    # 既有材質文字（不分大小寫、忽略空白）對到預設代號
    conn = op.get_bind()
    # （PostgreSQL 的序號不能被手動指定的 id 打亂，所以預設資料不指定 id，這裡用代號查回）
    for code, *_rest in MATERIALS:
        conn.execute(
            sa.text("UPDATE items SET material_id = (SELECT id FROM materials WHERE code = :code), material = :code "
                    "WHERE material_id IS NULL AND upper(replace(material, ' ', '')) = :key"),
            {"code": code, "key": code.replace(" ", "").upper()},
        )


def downgrade() -> None:
    with op.batch_alter_table('purchased_parts') as b:
        b.drop_column('weight')
    with op.batch_alter_table('items') as b:
        b.drop_index('ix_items_material_id')
        b.drop_constraint('fk_items_material_id', type_='foreignkey')
        b.drop_column('unit_cost')
        b.drop_column('surface_treatment')
        b.drop_column('heat_treatment')
        b.drop_column('material_id')
    op.drop_index('ix_process_options_kind', 'process_options')
    op.drop_table('process_options')
    op.drop_index('ix_materials_code', 'materials')
    op.drop_table('materials')
