"""P65 機種計算包與規格表：計算包、軸、紀錄、規格項目、發行版次。

Revision ID: 0051
Revises: 0050
"""

import sqlalchemy as sa

from alembic import op

revision = '0051'
down_revision = '0050'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'calc_packs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id'), nullable=False),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('variant', sa.String(100), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('calc_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_calc_packs_number', 'calc_packs', ['number'], unique=True)
    op.create_index('ix_calc_packs_model_document_id', 'calc_packs', ['model_document_id'])
    op.create_index('ix_calc_packs_project_id', 'calc_packs', ['project_id'])
    op.create_index('ix_calc_packs_calc_document_id', 'calc_packs', ['calc_document_id'])
    op.create_table(
        'calc_pack_axes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('pack_id', sa.Integer(), sa.ForeignKey('calc_packs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('axis_type', sa.String(16), nullable=False, server_default='c'),
        sa.Column('name', sa.String(100), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
    )
    op.create_index('ix_calc_pack_axes_pack_id', 'calc_pack_axes', ['pack_id'])
    op.create_table(
        'calc_pack_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('axis_id', sa.Integer(), sa.ForeignKey('calc_pack_axes.id', ondelete='CASCADE'), nullable=False),
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('calc_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.UniqueConstraint('axis_id', 'run_id', name='uq_calc_pack_runs'),
    )
    op.create_index('ix_calc_pack_runs_axis_id', 'calc_pack_runs', ['axis_id'])
    op.create_index('ix_calc_pack_runs_run_id', 'calc_pack_runs', ['run_id'])
    op.create_table(
        'calc_pack_specs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('pack_id', sa.Integer(), sa.ForeignKey('calc_packs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('axis_id', sa.Integer(), sa.ForeignKey('calc_pack_axes.id', ondelete='SET NULL'), nullable=True),
        sa.Column('key', sa.String(64), nullable=False, server_default=''),
        sa.Column('label', sa.String(100), nullable=False, server_default=''),
        sa.Column('label_en', sa.String(100), nullable=False, server_default=''),
        sa.Column('unit', sa.String(20), nullable=False, server_default=''),
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('calc_runs.id', ondelete='SET NULL'), nullable=True),
        sa.Column('value_key', sa.String(64), nullable=False, server_default=''),
        sa.Column('mode', sa.String(8), nullable=False, server_default='auto'),
        sa.Column('public_value', sa.Float(), nullable=True),
        sa.Column('better', sa.String(8), nullable=False, server_default=''),
        sa.Column('digits', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('requirement_id', sa.Integer(), sa.ForeignKey('requirements.id', ondelete='SET NULL'), nullable=True),
    )
    for c in ('pack_id', 'axis_id', 'run_id', 'requirement_id'):
        op.create_index(f'ix_calc_pack_specs_{c}', 'calc_pack_specs', [c])
    op.create_table(
        'calc_pack_releases',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('pack_id', sa.Integer(), sa.ForeignKey('calc_packs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('snapshot', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('released_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('pack_id', 'rev', name='uq_calc_pack_releases'),
    )
    op.create_index('ix_calc_pack_releases_pack_id', 'calc_pack_releases', ['pack_id'])


def downgrade() -> None:
    for t in ('calc_pack_releases', 'calc_pack_specs', 'calc_pack_runs', 'calc_pack_axes', 'calc_packs'):
        op.drop_table(t)
