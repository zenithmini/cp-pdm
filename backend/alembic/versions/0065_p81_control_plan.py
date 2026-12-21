"""P81 管制計畫：管制計畫與每列特性。

Revision ID: 0065
Revises: 0064
"""

import sqlalchemy as sa

from alembic import op

revision = '0065'
down_revision = '0064'
branch_labels = None
depends_on = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


def upgrade() -> None:
    op.create_table(
        'control_plans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False, index=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('phase', sa.String(12), nullable=False, server_default='production'),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('team', sa.String(255), nullable=False, server_default=''),
        sa.Column('status', sa.String(10), nullable=False, server_default='draft', index=True),
        sa.Column('based_on_revision', sa.String(8), nullable=True),
        sa.Column('fmea_id', sa.Integer(), sa.ForeignKey('fmeas.id', ondelete='SET NULL'), nullable=True),
        sa.Column('needs_review', sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column('review_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('created_by_id'),
        _user('released_by_id'),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('number', 'rev', name='uq_control_plans_number_rev'),
    )
    op.create_table(
        'control_plan_rows',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('control_plans.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('process', sa.String(200), nullable=False, server_default=''),
        sa.Column('characteristic', sa.String(200), nullable=False, server_default=''),
        sa.Column('char_type', sa.String(10), nullable=False, server_default='product'),
        sa.Column('special', sa.String(4), nullable=False, server_default=''),
        sa.Column('nominal', sa.Float(), nullable=True),
        sa.Column('usl', sa.Float(), nullable=True),
        sa.Column('lsl', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(16), nullable=False, server_default=''),
        sa.Column('spec_text', sa.String(255), nullable=False, server_default=''),
        sa.Column('method', sa.String(200), nullable=False, server_default=''),
        sa.Column('gauge_id', sa.Integer(), sa.ForeignKey('gauges.id', ondelete='SET NULL'), nullable=True),
        sa.Column('sample_size', sa.String(40), nullable=False, server_default=''),
        sa.Column('frequency', sa.String(80), nullable=False, server_default=''),
        sa.Column('control_method', sa.String(255), nullable=False, server_default=''),
        sa.Column('reaction_plan', sa.Text(), nullable=False, server_default=''),
        sa.Column('source', sa.String(12), nullable=False, server_default='manual'),
        sa.Column('match_key', sa.String(240), nullable=False, server_default=''),
        sa.Column('fmea_row_id', sa.Integer(), sa.ForeignKey('fmea_rows.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
    )


def downgrade() -> None:
    op.drop_table('control_plan_rows')
    op.drop_table('control_plans')
