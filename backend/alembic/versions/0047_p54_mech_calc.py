# ruff: noqa: E501
"""P54 機構計算工具箱：材料強度欄位與計算紀錄。

Revision ID: 0047
Revises: 0046
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0047'
down_revision = '0046'
branch_labels = None
depends_on = None

# 典型值（降伏 MPa、抗拉 MPa、楊氏 GPa、剛性 GPa）；以材料證明或規範為準。SKD11 依熱處理差異大，不預填。
STRENGTH = {
    "SS400": (245, 400, 206, 79),
    "S45C": (345, 570, 205, 79),
    "SCM440": (835, 980, 205, 79),
    "SUS304": (205, 520, 193, 74),
    "SUS316": (205, 520, 193, 74),
    "A6061": (245, 295, 69, 26),
    "A5052": (195, 230, 70, 26),
    "A7075": (505, 570, 72, 27),
    "C3604": (250, 335, 100, 37),
    "POM": (65, 65, 2.8, 1.0),
    "MC 尼龍": (80, 96, 3.5, 1.3),
}
# 彈簧鋼琴線：抗拉強度依線徑而異，這裡是線徑約 2 mm 的值
SPRING = [
    ("SWP-A", "彈簧用鋼琴線 A 種", "JIS G3522", 1720, 78.5),
    ("SWP-B", "彈簧用鋼琴線 B 種", "JIS G3522", 1960, 78.5),
]


def upgrade() -> None:
    with op.batch_alter_table('materials') as b:
        b.add_column(sa.Column('yield_strength', sa.Float(), nullable=True))
        b.add_column(sa.Column('tensile_strength', sa.Float(), nullable=True))
        b.add_column(sa.Column('elastic_modulus', sa.Float(), nullable=True))
        b.add_column(sa.Column('shear_modulus', sa.Float(), nullable=True))
    conn = op.get_bind()
    for code, (ys, ts, e, g) in STRENGTH.items():
        conn.execute(sa.text("UPDATE materials SET yield_strength = :ys, tensile_strength = :ts, elastic_modulus = :e, shear_modulus = :g "
                             "WHERE code = :code AND yield_strength IS NULL"), {"ys": ys, "ts": ts, "e": e, "g": g, "code": code})
    now = datetime.now(timezone.utc)
    for code, name, std, ts, g in SPRING:
        if conn.execute(sa.text("SELECT 1 FROM materials WHERE code = :c"), {"c": code}).first():
            continue
        conn.execute(sa.text(
            "INSERT INTO materials (code, name, category, density, standard, note, is_active, tensile_strength, elastic_modulus, shear_modulus, "
            "created_at, updated_at) VALUES (:code, :name, '碳鋼', 7.85, :std, '抗拉強度依線徑而異，預設為線徑約 2 mm 的值', :act, :ts, 206, :g, :now, :now)"),
            {"code": code, "name": name, "std": std, "ts": ts, "g": g, "now": now, "act": True})

    op.create_table(
        'calc_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('tool', sa.String(16), nullable=False),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('inputs', sa.JSON(), nullable=True),
        sa.Column('outputs', sa.JSON(), nullable=True),
        sa.Column('checks', sa.JSON(), nullable=True),
        sa.Column('ok', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('source', sa.JSON(), nullable=True),
        sa.Column('calc_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_calc_runs_number', 'calc_runs', ['number'], unique=True)
    op.create_index('ix_calc_runs_tool', 'calc_runs', ['tool'])
    op.create_index('ix_calc_runs_document_id', 'calc_runs', ['document_id'])
    op.create_index('ix_calc_runs_part_id', 'calc_runs', ['part_id'])
    op.create_index('ix_calc_runs_calc_document_id', 'calc_runs', ['calc_document_id'])


def downgrade() -> None:
    op.drop_table('calc_runs')
    conn = op.get_bind()
    for code, *_ in SPRING:
        conn.execute(sa.text("UPDATE items SET material_id = NULL WHERE material_id IN (SELECT id FROM materials WHERE code = :c)"), {"c": code})
        conn.execute(sa.text("DELETE FROM materials WHERE code = :c"), {"c": code})
    with op.batch_alter_table('materials') as b:
        b.drop_column('shear_modulus')
        b.drop_column('elastic_modulus')
        b.drop_column('tensile_strength')
        b.drop_column('yield_strength')
