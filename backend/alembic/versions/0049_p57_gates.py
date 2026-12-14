# ruff: noqa: E501
"""P57 設計階段閘門：閘門範本、專案閘門設定、專案閘門。

Revision ID: 0049
Revises: 0048
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = '0049'
down_revision = '0048'
branch_labels = None
depends_on = None

DEFAULT_NAME = '機構設計一般（轉台／搖擺頭）'
DEFAULT_DESC = "DR0 構想、DR1 基本設計、DR2 細部設計、DR3 試作四道閘門；交付階段名稱請對應專案交付清單的階段"
DEFAULT_STAGES = [{'key': 'dr0',
  'name': 'DR0 構想',
  'dr_stage': 'dr0',
  'milestone': '構想設計',
  'checks': [{'type': 'deliverables_done', 'required': True, 'params': {}},
             {'type': 'dr_held', 'required': True, 'params': {}},
             {'type': 'requirements_approved', 'required': True, 'params': {}}],
  'manual': [{'text': '客戶規格（精度、負荷、轉速、介面）已確認', 'hint': '規格書或客戶會議紀錄'}, {'text': '已比較既有機種，確認沿用與新設計範圍', 'hint': '相似機種、共用件'}]},
 {'key': 'dr1',
  'name': 'DR1 基本設計',
  'dr_stage': 'dr1',
  'milestone': '基本設計',
  'checks': [{'type': 'deliverables_done', 'required': True, 'params': {}},
             {'type': 'dr_held', 'required': True, 'params': {}},
             {'type': 'dr_actions_closed', 'required': True, 'params': {'stages': ['dr0', 'dr1']}},
             {'type': 'mech_runs_ok', 'required': True, 'params': {}},
             {'type': 'cost_within_target', 'required': True, 'params': {}},
             {'type': 'fmea_exists', 'required': False, 'params': {}}],
  'manual': [{'text': '主要外購件（馬達、軸承、滾齒凸輪／減速機）選型已確認', 'hint': '機構計算紀錄與型錄'}]},
 {'key': 'dr2',
  'name': 'DR2 細部設計',
  'dr_stage': 'dr2',
  'milestone': '細部設計',
  'checks': [{'type': 'deliverables_done', 'required': True, 'params': {}},
             {'type': 'dr_held', 'required': True, 'params': {}},
             {'type': 'dr_actions_closed', 'required': True, 'params': {'stages': []}},
             {'type': 'requirements_verified', 'required': True, 'params': {}},
             {'type': 'calcs_approved', 'required': True, 'params': {}},
             {'type': 'fmea_high_closed', 'required': True, 'params': {}},
             {'type': 'annotation_clean', 'required': True, 'params': {}},
             {'type': 'self_checks_done', 'required': True, 'params': {}},
             {'type': 'cost_within_target', 'required': False, 'params': {}}],
  'manual': []},
 {'key': 'dr3',
  'name': 'DR3 試作',
  'dr_stage': 'dr3',
  'milestone': '試作',
  'checks': [{'type': 'dr_held', 'required': True, 'params': {}},
             {'type': 'proto_issues_closed', 'required': True, 'params': {'severities': ['A', 'B']}},
             {'type': 'dr_actions_closed', 'required': True, 'params': {'stages': ['all']}},
             {'type': 'requirements_verified', 'required': True, 'params': {}}],
  'manual': [{'text': '試作機精度與運轉測試報告已確認', 'hint': '分度精度、重複定位、溫升、噪音'}]}]


def upgrade() -> None:
    t = op.create_table(
        'gate_templates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('stages', sa.JSON(), nullable=False),
        sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'project_gate_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('template_id', sa.Integer(), sa.ForeignKey('gate_templates.id', ondelete='SET NULL')),
        sa.Column('approver_ids', sa.JSON(), nullable=False),
        sa.Column('cost_target', sa.Float()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'project_gates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
        sa.Column('stage_key', sa.String(32), nullable=False),
        sa.Column('manual', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),
        sa.Column('comment', sa.Text(), nullable=False, server_default=''),
        sa.Column('conditions', sa.JSON(), nullable=False),
        sa.Column('snapshot', sa.JSON()),
        sa.Column('history', sa.JSON(), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('requested_at', sa.DateTime(timezone=True)),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('decided_at', sa.DateTime(timezone=True)),
        sa.Column('reminded_on', sa.Date()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('project_id', 'stage_key', name='uq_project_gate_stage'),
    )
    op.create_index('ix_project_gates_project_id', 'project_gates', ['project_id'])
    op.create_index('ix_project_gates_status', 'project_gates', ['status'])
    now = datetime.now(timezone.utc)
    op.bulk_insert(t, [{'name': DEFAULT_NAME, 'description': DEFAULT_DESC, 'stages': DEFAULT_STAGES, 'is_default': True,
                        'is_active': True, 'created_at': now, 'updated_at': now}])


def downgrade() -> None:
    op.drop_index('ix_project_gates_status', table_name='project_gates')
    op.drop_index('ix_project_gates_project_id', table_name='project_gates')
    op.drop_table('project_gates')
    op.drop_table('project_gate_settings')
    op.drop_table('gate_templates')
