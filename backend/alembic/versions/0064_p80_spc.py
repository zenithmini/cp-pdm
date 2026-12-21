"""P80 量測統計與製程能力（SPC）：管制項目、手動量測點、判異異常。

Revision ID: 0064
Revises: 0063
"""

import sqlalchemy as sa

from alembic import op

revision = '0064'
down_revision = '0063'
branch_labels = None
depends_on = None


def _user(name: str, index: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=index)


def upgrade() -> None:
    op.create_table(
        'spc_characteristics',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, unique=True, index=True),
        sa.Column('name', sa.String(200), nullable=False, server_default=''),
        sa.Column('source', sa.String(16), nullable=False, server_default='manual', index=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('match_key', sa.String(240), nullable=False, server_default=''),
        sa.Column('kind_filter', sa.String(16), nullable=False, server_default=''),
        sa.Column('supplier', sa.String(200), nullable=False, server_default=''),
        sa.Column('nominal', sa.Float(), nullable=True),
        sa.Column('usl', sa.Float(), nullable=True),
        sa.Column('lsl', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(16), nullable=False, server_default='mm'),
        sa.Column('subgroup_size', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('baseline', sa.JSON(), nullable=False),
        sa.Column('baseline_size', sa.Integer(), nullable=False, server_default='25'),
        sa.Column('excluded', sa.JSON(), nullable=False),
        sa.Column('cpk_target', sa.Float(), nullable=False, server_default='1.33'),
        sa.Column('rules', sa.JSON(), nullable=False),
        _user('owner_id', True),
        sa.Column('status', sa.String(12), nullable=False, server_default='active', index=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'spc_points',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('characteristic_id', sa.Integer(), sa.ForeignKey('spc_characteristics.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('label', sa.String(100), nullable=False, server_default=''),
        sa.Column('measured_on', sa.Date(), nullable=False, index=True),
        sa.Column('values', sa.JSON(), nullable=False),
        sa.Column('note', sa.String(255), nullable=False, server_default=''),
        _user('by_id'),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'spc_alarms',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('characteristic_id', sa.Integer(), sa.ForeignKey('spc_characteristics.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('rule', sa.String(8), nullable=False),
        sa.Column('point_key', sa.String(64), nullable=False),
        sa.Column('point_label', sa.String(200), nullable=False, server_default=''),
        sa.Column('detected_on', sa.Date(), nullable=False, index=True),
        sa.Column('value', sa.Float(), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='open', index=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('quality_issue_id', sa.Integer(), sa.ForeignKey('quality_issues.id', ondelete='SET NULL'), nullable=True),
        _user('by_id'),
        sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('characteristic_id', 'rule', 'point_key', name='uq_spc_alarm_point'),
    )


def downgrade() -> None:
    op.drop_table('spc_alarms')
    op.drop_table('spc_points')
    op.drop_table('spc_characteristics')
