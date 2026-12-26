"""P105 工作派工：工作、連結圖面、前置關係、工作範本、專案負責人。

Revision ID: 0085
Revises: 0084
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0085'
down_revision = '0084'
branch_labels = None
depends_on = None

ITEMS = [
    {'stage': '需求確認', 'name': '需求規格確認', 'note': '確認盤面、負載、精度、轉速與使用條件。', 'hours': None},
    {'stage': '需求確認', 'name': '設備介面確認', 'note': '確認機台安裝、干涉範圍、配線與油氣介面。', 'hours': None},
    {'stage': '方案設計', 'name': '機構配置與方案比較', 'note': '完成四／五軸配置、空間配置與方案比較。', 'hours': None},
    {'stage': '方案設計', 'name': '傳動與關鍵零件選型', 'note': '確認馬達、軸承、傳動、編碼器與夾緊機構選型。', 'hours': None},
    {'stage': '細部設計', 'name': '3D 機構細部設計', 'note': '完成零件、組立與配合公差設計。', 'hours': None},
    {'stage': '細部設計', 'name': '干涉檢查與設計審查', 'note': '確認運動干涉、組裝可行性與設計審查事項。', 'hours': None},
    {'stage': '圖面發行', 'name': '2D 加工圖與組立圖', 'note': '完成尺寸、公差、材質、熱處理與加工註記。', 'hours': None},
    {'stage': '圖面發行', 'name': 'BOM 與圖面發行', 'note': '核對料號、版本、BOM 與正式發圖清單。', 'hours': None},
    {'stage': '設計驗證', 'name': '試作組裝與問題改善', 'note': '記錄試作、組裝問題及改善結果。', 'hours': None},
    {'stage': '設計驗證', 'name': '精度與功能驗證', 'note': '依專案需求驗證定位精度、負載、剛性及運轉功能。', 'hours': None},
    {'stage': '結案', 'name': '驗證報告與最終改版', 'note': '整理測試結果、設計修正與最終圖面版本。', 'hours': None},
    {'stage': '結案', 'name': '資料歸檔與結案確認', 'note': '確認交付清單、文件歸檔與未結事項。', 'hours': None},
]


def upgrade() -> None:
    op.create_table(
        'work_tasks',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE')),
        sa.Column('stage', sa.String(100), nullable=False),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('assigned_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('start_date', sa.Date()),
        sa.Column('due_date', sa.Date()),
        sa.Column('hours', sa.Float()),
        sa.Column('priority', sa.String(8), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('blocked', sa.Text(), nullable=False),
        sa.Column('blocked_at', sa.DateTime(timezone=True)),
        sa.Column('completed_at', sa.DateTime(timezone=True)),
        sa.Column('reminded_stage', sa.String(16), nullable=False, server_default=''),
        sa.Column('reminded_on', sa.Date()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for c in ('project_id', 'owner_id', 'assigned_by_id', 'due_date'):
        op.create_index(f'ix_work_tasks_{c}', 'work_tasks', [c])
    op.create_table(
        'work_task_members',
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
    )
    op.create_table(
        'work_task_dependencies',
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('depends_on_id', sa.Integer(), sa.ForeignKey('work_tasks.id', ondelete='CASCADE'), primary_key=True),
    )
    op.create_table(
        'work_task_documents',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('baseline_version_id', sa.Integer()),
        sa.Column('reference', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint('task_id', 'document_id', name='uq_work_task_document'),
    )
    op.create_index('ix_work_task_documents_task_id', 'work_task_documents', ['task_id'])
    op.create_index('ix_work_task_documents_document_id', 'work_task_documents', ['document_id'])
    templates = op.create_table(
        'work_task_templates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('items', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.bulk_insert(templates, [{
        'name': '標準設計流程', 'description': '轉台與搖擺頭開發的 12 項標準工作', 'items': ITEMS, 'updated_at': datetime.now(timezone.utc),
    }])
    with op.batch_alter_table('projects') as t:
        t.add_column(sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', name='fk_projects_owner_id')))
        t.create_index('ix_projects_owner_id', ['owner_id'])
    with op.batch_alter_table('deliverables') as t:
        t.add_column(sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', name='fk_deliverables_task_id', ondelete='SET NULL')))
        t.create_index('ix_deliverables_task_id', ['task_id'])
    with op.batch_alter_table('timesheet_entries') as t:
        t.add_column(sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', name='fk_timesheet_entries_task_id', ondelete='SET NULL')))
        t.create_index('ix_timesheet_entries_task_id', ['task_id'])


def downgrade() -> None:
    for table, col in (('timesheet_entries', 'task_id'), ('deliverables', 'task_id'), ('projects', 'owner_id')):
        with op.batch_alter_table(table) as t:
            t.drop_index(f'ix_{table}_{col}')
            t.drop_constraint(f'fk_{table}_{col}', type_='foreignkey')
            t.drop_column(col)
    for table in ('work_task_templates', 'work_task_documents', 'work_task_dependencies', 'work_task_members', 'work_tasks'):
        op.drop_table(table)
