"""P43：設計工時與專案成本

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-16 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0036'
down_revision = '0035'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('hourly_rate', sa.Float(), nullable=True))
    with op.batch_alter_table('projects') as b:
        b.add_column(sa.Column('budget_hours', sa.Float(), nullable=True))
    with op.batch_alter_table('project_milestones') as b:
        b.add_column(sa.Column('budget_hours', sa.Float(), nullable=True))
    op.create_table(
        'timesheet_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('work_date', sa.Date(), nullable=False),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id'), nullable=False),
        sa.Column('activity', sa.String(32), nullable=False, server_default='設計'),
        sa.Column('hours', sa.Float(), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('deliverable_id', sa.Integer(), sa.ForeignKey('deliverables.id', ondelete='SET NULL'), nullable=True),
        sa.Column('change_notice_id', sa.Integer(), sa.ForeignKey('change_notices.id', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('user_id', 'work_date', 'project_id', 'activity', 'document_id', 'deliverable_id', 'change_notice_id'):
        op.create_index(f'ix_timesheet_entries_{col}', 'timesheet_entries', [col])


def downgrade() -> None:
    op.drop_table('timesheet_entries')
    with op.batch_alter_table('project_milestones') as b:
        b.drop_column('budget_hours')
    with op.batch_alter_table('projects') as b:
        b.drop_column('budget_hours')
    with op.batch_alter_table('users') as b:
        b.drop_column('hourly_rate')
