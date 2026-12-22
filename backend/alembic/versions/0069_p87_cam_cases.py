"""P87 滾齒凸輪設計案例庫。

Revision ID: 0069
Revises: 0068
"""

import sqlalchemy as sa

from alembic import op

revision = '0069'
down_revision = '0068'
branch_labels = None
depends_on = None


def upgrade() -> None:
    F = sa.Float()
    op.create_table(
        'cam_cases',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False, unique=True, index=True),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('cam_type', sa.String(16), nullable=False, server_default='lead', index=True),
        sa.Column('axis', sa.String(16), nullable=False, server_default='c'),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='design', index=True),
        sa.Column('z', sa.Integer(), nullable=True),
        sa.Column('starts', sa.Integer(), nullable=True),
        sa.Column('stops', sa.Integer(), nullable=True),
        *[sa.Column(k, F, nullable=True) for k in ('turret_r', 'center', 'roller_d', 'roller_w', 'wrap', 'theta_h')],
        sa.Column('curve', sa.String(16), nullable=False, server_default=''),
        sa.Column('pressure_max', F, nullable=True),
        sa.Column('preload', F, nullable=True),
        sa.Column('preload_note', sa.String(200), nullable=False, server_default=''),
        *[sa.Column(k, F, nullable=True) for k in ('ratio', 'max_rpm', 't_rated', 't_max')],
        sa.Column('cam_material', sa.String(100), nullable=False, server_default=''),
        sa.Column('cam_hardness', sa.String(50), nullable=False, server_default=''),
        sa.Column('roller_part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True),
        *[sa.Column(k, F, nullable=True) for k in ('acc_design', 'acc_measured', 'repeat_measured', 'backlash')],
        sa.Column('verdict', sa.String(16), nullable=False, server_default='unknown', index=True),
        sa.Column('summary', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'cam_case_links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('case_id', sa.Integer(), sa.ForeignKey('cam_cases.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('ref_id', sa.Integer(), nullable=False, index=True),
        sa.Column('role', sa.String(16), nullable=False, server_default=''),
        sa.UniqueConstraint('case_id', 'kind', 'ref_id'),
    )


def downgrade() -> None:
    op.drop_table('cam_case_links')
    op.drop_table('cam_cases')
