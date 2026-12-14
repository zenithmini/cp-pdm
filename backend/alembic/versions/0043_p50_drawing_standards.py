"""P50：圖面標註標準化檢查

Revision ID: 0043
Revises: 0042
Create Date: 2027-02-03 10:00:00
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0043'
down_revision = '0042'
branch_labels = None
depends_on = None

# (code, name, kind, category, pattern, pattern_b, values, threshold, level, message)
SEED = [
    ("GEN_TOL", "一般公差註記", "require", "",
     r"ISO\s*2768|JIS\s*B\s*0405|未註(?:公差|尺寸公差)|一般公差", "", [], None, "error",
     "圖面要註明一般公差（例如 ISO 2768-m 或 JIS B 0405 中級）"),
    ("RA_STD", "粗糙度標準值", "allowed", "roughness", "", "",
     ["Ra0.4", "Ra0.8", "Ra1.6", "Ra3.2", "Ra6.3", "Ra12.5", "Ra25"], None, "error",
     "表面粗糙度請用公司標準值 Ra 0.4／0.8／1.6／3.2／6.3／12.5／25"),
    ("OLD_ROUGH", "不用舊粗糙度符號", "forbid", "", r"▽|Rmax", "", [], None, "warning",
     "▽ 三角符號與 Rmax 是舊標準，請改用 Ra／Rz 標註"),
    ("HT_HARD", "熱處理要寫硬度", "if_then", "", r"淬火|高週波|高周波|滲碳|渗碳|調質|氮化",
     r"HRC|HV|HB|HRB|HS", [], None, "error", "註明熱處理時要同時寫硬度（HRC／HV）"),
    ("TOL_MIN", "± 公差過小", "tolerance_min", "", "", "", [], 0.005, "warning",
     "± 公差小於 0.005 mm，請確認現場加工與量測做得到"),
    ("MAT_MATCH", "材質與料號一致", "material_match", "", "", "", [], None, "error",
     "圖面材質要與料號主檔材質一致"),
    ("FIT_PREF", "優選配合", "allowed", "fit", "", "",
     ["H7", "H8", "h6", "h7", "g6", "f7", "k6", "m6", "n6", "p6", "js6"], None, "warning",
     "配合公差請優先用公司優選等級"),
]


def upgrade() -> None:
    t = op.create_table(
        'drawing_rules',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(40), nullable=False),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('category', sa.String(20), nullable=False, server_default=''),
        sa.Column('pattern', sa.Text(), nullable=False, server_default=''),
        sa.Column('pattern_b', sa.Text(), nullable=False, server_default=''),
        sa.Column('values', sa.JSON(), nullable=True),
        sa.Column('threshold', sa.Float(), nullable=True),
        sa.Column('level', sa.String(10), nullable=False, server_default='warning'),
        sa.Column('message', sa.Text(), nullable=False, server_default=''),
        sa.Column('standard_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('clause', sa.String(500), nullable=False, server_default=''),
        sa.Column('applies_to', sa.JSON(), nullable=True),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_drawing_rules_code', 'drawing_rules', ['code'], unique=True)
    op.create_index('ix_drawing_rules_standard_document_id', 'drawing_rules', ['standard_document_id'])
    op.create_table(
        'annotation_checks',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('findings', sa.JSON(), nullable=True),
        sa.Column('annotations', sa.JSON(), nullable=True),
        sa.Column('rules_hash', sa.String(64), nullable=False, server_default=''),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('waived_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('waived_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('waive_reason', sa.Text(), nullable=False, server_default=''),
    )
    op.create_index('ix_annotation_checks_document_id', 'annotation_checks', ['document_id'])
    op.create_index('ix_annotation_checks_status', 'annotation_checks', ['status'])
    now = datetime.now(timezone.utc)
    op.bulk_insert(t, [
        {"code": c, "name": n, "kind": k, "category": cat, "pattern": p, "pattern_b": pb, "values": vals, "threshold": th,
         "level": lv, "message": msg, "clause": "", "applies_to": {}, "seq": (i + 1) * 10, "active": True,
         "created_at": now, "updated_at": now}
        for i, (c, n, k, cat, p, pb, vals, th, lv, msg) in enumerate(SEED)
    ])


def downgrade() -> None:
    op.drop_index('ix_annotation_checks_status', 'annotation_checks')
    op.drop_index('ix_annotation_checks_document_id', 'annotation_checks')
    op.drop_table('annotation_checks')
    op.drop_index('ix_drawing_rules_standard_document_id', 'drawing_rules')
    op.drop_index('ix_drawing_rules_code', 'drawing_rules')
    op.drop_table('drawing_rules')
