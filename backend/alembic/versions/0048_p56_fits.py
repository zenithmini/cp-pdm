# ruff: noqa: E501
"""P56 配合與公差：公司常用配合表。

Revision ID: 0048
Revises: 0047
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0048'
down_revision = '0047'
branch_labels = None
depends_on = None

DEFAULT_FITS = [
    ("H7", "g6", "轉盤定位銷孔、定位軸肩：可滑動、精密定位"),
    ("H7", "h6", "滑動配合：可拆裝的定位件、導套"),
    ("H7", "js6", "過渡：齒輪、皮帶輪輪轂，木槌可敲入"),
    ("H7", "k6", "過渡：凸輪軸軸承座、聯軸器，輕壓入"),
    ("H7", "m6", "過渡偏緊：齒輪與軸、需拆卸的壓入件"),
    ("H7", "n6", "輕壓入：襯套、需傳遞小扭矩的輪轂"),
    ("H7", "p6", "壓入：襯套、定位銷不拆卸"),
    ("H7", "r6", "壓入：轉盤輪轂（需鍵輔助傳扭）"),
    ("H7", "s6", "熱裝：轉盤與主軸、蝸輪輪圈，靠干涉傳遞扭矩"),
    ("H8", "f7", "轉動配合：一般軸承座的滑動軸、油潤滑軸頸"),
    ("H8", "e8", "鬆轉動：長軸、多支點軸、溫差大的地方"),
    ("H9", "d9", "鬆配合：粗定位、大間隙的連桿銷"),
]


def upgrade() -> None:
    t = op.create_table(
        'common_fits',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('hole', sa.String(8), nullable=False),
        sa.Column('shaft', sa.String(8), nullable=False),
        sa.Column('usage', sa.String(255), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(t, [{"hole": h, "shaft": s, "usage": u, "sort": i * 10, "is_active": True, "created_at": now, "updated_at": now}
                       for i, (h, s, u) in enumerate(DEFAULT_FITS)])


def downgrade() -> None:
    op.drop_table('common_fits')
