# ruff: noqa: E501
"""P53：設計檢查清單 DFM／DFA

Revision ID: 0046
Revises: 0045
Create Date: 2027-03-03 10:00:00
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0046'
down_revision = '0045'
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)

# (製程, 代號, 標題, 說明, 嚴重度, check, param, ref_param, value, 材質分類)
RULES = [
    ("sheet_metal", "SM01", "內折彎半徑 ≥ 板厚", "內 R 太小外側會裂，尤其不鏽鋼與鋁。一般取 R ≥ 1t，硬鋁 ≥ 2t。", "must", "param_ratio_min", "BR", "T", 1.0, ""),
    ("sheet_metal", "SM02", "折邊長 ≥ 4 × 板厚", "折邊太短下模放不住，折不出來或尺寸不穩。", "must", "param_ratio_min", "FL", "T", 4.0, ""),
    ("sheet_metal", "SM03", "孔到折彎線距離 ≥ 2.5 × 板厚", "孔太靠近折彎線，折彎後孔會變形；來不及時改成長孔或加工藝缺口。", "should", "param_ratio_min", "HE", "T", 2.5, ""),
    ("sheet_metal", "SM04", "板厚在折彎機能力內（≤ 6 mm）", "廠內折彎機 6 mm 以上需外包或改焊接結構。", "should", "param_max", "T", "", 6.0, ""),
    ("sheet_metal", "SM05", "沖孔孔徑 ≥ 板厚", "孔徑小於板厚時沖頭易斷，改雷射或鑽孔並註明。", "should", "param_ratio_min", "HDIA", "T", 1.0, ""),
    ("sheet_metal", "SM06", "折彎交角處有讓位切口", "兩折邊相交處沒有讓位切口會撕裂或鼓起。", "should", "", "", "", None, ""),
    ("sheet_metal", "SM07", "同一零件折彎 R 與方向盡量統一", "減少換模與翻面次數。", "should", "", "", "", None, ""),
    ("sheet_metal", "SM08", "展開圖可排料、折彎順序不干涉", "確認折彎時已折的邊不會撞到上模或機台。", "must", "", "", "", None, ""),
    ("sheet_metal", "SM09", "不鏽鋼外觀面避免焊接與壓痕", "外觀件指定保護膜與折彎方向。", "should", "", "", "", None, "不鏽鋼"),
    ("machining", "MC01", "槽深 ÷ 內角 R ≤ 6", "內角 R 太小要用細長刀，易斷且慢；口袋深度 6 倍以內較好加工。", "should", "param_ratio_max", "DEPTH", "RC", 6.0, ""),
    ("machining", "MC02", "鑽孔深度 ÷ 孔徑 ≤ 5", "深孔要用槍鑽或分段排屑，成本高、易偏。", "should", "param_ratio_max", "HD", "HDIA", 5.0, ""),
    ("machining", "MC03", "最小壁厚 ≥ 1.5 mm", "薄壁加工會振動變形，鋁件至少 1 mm、鋼件 1.5 mm。", "should", "param_min", "WALL", "", 1.5, ""),
    ("machining", "MC04", "內角有 R（≥ 0.5 mm），不畫成直角", "銑刀做不出內直角；需要直角時改用清角孔或線切割並註明。", "must", "param_min", "RC", "", 0.5, ""),
    ("machining", "MC05", "加工面盡量一次裝夾完成、基準一致", "減少翻面與重新找正造成的誤差。", "should", "", "", "", None, ""),
    ("machining", "MC06", "螺紋孔深度 ≤ 2.5D 並有導角", "螺紋太深攻牙易斷；盲孔底部預留不完全牙。", "should", "", "", "", None, ""),
    ("machining", "MC07", "公差與粗糙度只用在功能面", "非功能面用一般公差與 Ra 6.3，避免不必要的精加工。", "should", "", "", "", None, ""),
    ("machining", "MC08", "刀具可到達，沒有無法加工的倒勾或封閉內腔", "", "must", "", "", "", None, ""),
    ("turning", "TN01", "長度 ÷ 外徑 ≤ 10", "細長軸車削會讓刀與振動，超過 10 倍要中心架或改研磨。", "should", "param_ratio_max", "L", "D", 10.0, ""),
    ("turning", "TN02", "螺紋與研磨面有退刀槽", "沒有退刀槽，螺紋末端與研磨砂輪退不出來。", "must", "", "", "", None, ""),
    ("turning", "TN03", "階級軸過渡處有 R 或倒角", "降低應力集中，也方便軸承與零件裝入。", "should", "", "", "", None, ""),
    ("turning", "TN04", "同軸度要求的外徑在一次裝夾完成", "", "should", "", "", "", None, ""),
    ("turning", "TN05", "外徑在車床能力內（≤ 300 mm）", "", "should", "param_max", "D", "", 300.0, ""),
    ("welding", "WD01", "焊槍可達，焊道兩側有施焊空間", "焊道在狹窄角落或內側時改成分段組焊或改結構。", "must", "", "", "", None, ""),
    ("welding", "WD02", "焊後須加工的面預留加工量並註明", "機架安裝面焊後會變形，要標示焊後加工。", "must", "", "", "", None, ""),
    ("welding", "WD03", "避免焊道集中與交叉", "焊道集中會造成變形與殘留應力。", "should", "", "", "", None, ""),
    ("welding", "WD04", "標註焊接符號、焊腳長與焊接長度", "", "must", "", "", "", None, ""),
    ("welding", "WD05", "大型焊接件註明焊後消除應力", "退火或振動消除應力，避免加工後變形。", "should", "", "", "", None, ""),
    ("casting", "CS01", "最小壁厚 ≥ 5 mm", "砂模鑄鐵太薄會澆不滿。", "must", "param_min", "WALL", "", 5.0, ""),
    ("casting", "CS02", "有拔模角", "一般 1～3°。", "must", "", "", "", None, ""),
    ("casting", "CS03", "有加工基準與加工裕量", "", "should", "", "", "", None, ""),
    ("casting", "CS04", "壁厚均勻，避免孤立厚肉", "厚肉處會縮孔。", "should", "", "", "", None, ""),
    ("molding", "MD01", "壁厚 ≥ 1.0 mm", "", "should", "param_min", "WALL", "", 1.0, ""),
    ("molding", "MD02", "壁厚 ≤ 4.0 mm", "太厚會縮水與冷卻時間長。", "should", "param_max", "WALL", "", 4.0, ""),
    ("molding", "MD03", "拔模角 ≥ 0.5°", "", "must", "", "", "", None, ""),
    ("molding", "MD04", "肋厚 ≤ 壁厚 × 0.6", "肋太厚背面會縮水。", "should", "", "", "", None, ""),
    ("molding", "MD05", "避免倒勾，必要時設計滑塊", "", "should", "", "", "", None, ""),
]


SHEET_FIELDS = [
    {"key": k, "label": lb, "unit": "mm", "type": "number", "required": req, "bbox": bb, "options": []}
    for k, lb, req, bb in (("T", "板厚", True, 2), ("BR", "折彎內R", False, None), ("FL", "最短折邊", False, None),
                           ("HE", "孔邊距", False, None), ("HDIA", "最小孔徑", False, None))
]


def upgrade() -> None:
    rules = op.create_table(
        'dfm_rules',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('process', sa.String(16), nullable=False),
        sa.Column('code', sa.String(32), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('guidance', sa.Text(), nullable=False, server_default=''),
        sa.Column('severity', sa.String(8), nullable=False, server_default='should'),
        sa.Column('check', sa.String(16), nullable=False, server_default=''),
        sa.Column('param', sa.String(32), nullable=False, server_default=''),
        sa.Column('ref_param', sa.String(32), nullable=False, server_default=''),
        sa.Column('value', sa.Float(), nullable=True),
        sa.Column('material_category', sa.String(40), nullable=False, server_default=''),
        sa.Column('standard_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('clause', sa.String(64), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    op.create_index('ix_dfm_rules_process', 'dfm_rules', ['process'])
    op.create_index('ix_dfm_rules_code', 'dfm_rules', ['code'], unique=True)
    now = datetime.now(timezone.utc)
    op.bulk_insert(rules, [
        {"process": p, "code": c, "title": t, "guidance": g, "severity": s, "check": ck, "param": pa, "ref_param": rp, "value": v,
         "material_category": mc, "clause": "", "sort": i, "is_active": True, "created_at": now, "updated_at": now}
        for i, (p, c, t, g, s, ck, pa, rp, v, mc) in enumerate(RULES)
    ])
    # 鈑金件零件族：讓鈑金規則可以從料號參數自動判定（已有同代號時不動）
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT 1 FROM item_families WHERE code = 'SHEET'")).first():
        seq = conn.execute(sa.text("SELECT COALESCE(MAX(seq), 0) + 1 FROM item_families")).scalar()
        fams = sa.table('item_families', sa.column('code', sa.String), sa.column('name', sa.String), sa.column('description', sa.Text),
                        sa.column('keywords', sa.String), sa.column('fields', sa.JSON), sa.column('seq', sa.Integer),
                        sa.column('active', sa.Boolean), sa.column('created_at', sa.DateTime(timezone=True)))
        op.bulk_insert(fams, [{"code": "SHEET", "name": "鈑金件", "description": "DFM 鈑金規則用的參數（P53）",
                               "keywords": "鈑金,板金,折彎件", "fields": SHEET_FIELDS, "seq": seq, "active": True, "created_at": now}])

    op.create_table(
        'dfm_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('processes', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('completed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('completed_at', TZ, nullable=True),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    op.create_index('ix_dfm_reviews_document_id', 'dfm_reviews', ['document_id'], unique=True)
    op.create_index('ix_dfm_reviews_status', 'dfm_reviews', ['status'])

    op.create_table(
        'dfm_review_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('review_id', sa.Integer(), sa.ForeignKey('dfm_reviews.id', ondelete='CASCADE'), nullable=False),
        sa.Column('rule_id', sa.Integer(), sa.ForeignKey('dfm_rules.id', ondelete='SET NULL'), nullable=True),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('process', sa.String(16), nullable=False, server_default=''),
        sa.Column('code', sa.String(32), nullable=False, server_default=''),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('guidance', sa.Text(), nullable=False, server_default=''),
        sa.Column('severity', sa.String(8), nullable=False, server_default='should'),
        sa.Column('auto_result', sa.String(8), nullable=False, server_default=''),
        sa.Column('auto_text', sa.String(255), nullable=False, server_default=''),
        sa.Column('result', sa.String(8), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('countermeasure', sa.Text(), nullable=False, server_default=''),
        sa.Column('resolved', sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index('ix_dfm_review_items_review_id', 'dfm_review_items', ['review_id'])
    op.create_index('ix_dfm_review_items_rule_id', 'dfm_review_items', ['rule_id'])

    op.create_table(
        'dfa_analyses',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('version_label', sa.String(32), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('totals', sa.JSON(), nullable=True),
        sa.Column('copied_from_id', sa.Integer(), sa.ForeignKey('dfa_analyses.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('completed_at', TZ, nullable=True),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    op.create_index('ix_dfa_analyses_document_id', 'dfa_analyses', ['document_id'])
    op.create_index('ix_dfa_analyses_status', 'dfa_analyses', ['status'])

    op.create_table(
        'dfa_rows',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('analysis_id', sa.Integer(), sa.ForeignKey('dfa_analyses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('path', sa.String(64), nullable=False, server_default=''),
        sa.Column('number', sa.String(64), nullable=False, server_default=''),
        sa.Column('name', sa.String(255), nullable=False, server_default=''),
        sa.Column('quantity', sa.Float(), nullable=False, server_default='1'),
        sa.Column('kind', sa.String(16), nullable=False, server_default='make'),
        sa.Column('moves', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('diff_material', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('separate', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('all_needed', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('handling', sa.String(16), nullable=False, server_default='easy'),
        sa.Column('insertion', sa.String(16), nullable=False, server_default='align'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('idea', sa.Text(), nullable=False, server_default=''),
    )
    op.create_index('ix_dfa_rows_analysis_id', 'dfa_rows', ['analysis_id'])


def downgrade() -> None:
    op.execute("UPDATE items SET family_id = NULL, params = NULL WHERE family_id IN (SELECT id FROM item_families WHERE code = 'SHEET')")
    op.execute("DELETE FROM item_families WHERE code = 'SHEET'")
    op.drop_table('dfa_rows')
    op.drop_table('dfa_analyses')
    op.drop_table('dfm_review_items')
    op.drop_table('dfm_reviews')
    op.drop_table('dfm_rules')
