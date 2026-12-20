"""P71 例行維護：維護工作與紀錄。

Revision ID: 0056
Revises: 0055
"""

import sqlalchemy as sa

from alembic import op

revision = '0056'
down_revision = '0055'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'maintenance_tasks',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(60), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('frequency', sa.String(10), nullable=False, server_default='weekly'),
        sa.Column('steps', sa.Text(), nullable=False, server_default=''),
        sa.Column('expected', sa.Text(), nullable=False, server_default=''),
        sa.Column('link', sa.String(200), nullable=False, server_default=''),
        sa.Column('auto_check', sa.String(20), nullable=False, server_default=''),
        sa.Column('assignee_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('backup_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('next_due', sa.Date(), nullable=True),
        sa.Column('remind_days', sa.Integer(), nullable=False, server_default='7'),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('auto_failed_on', sa.Date(), nullable=True),
        sa.Column('auto_message', sa.Text(), nullable=False, server_default=''),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('builtin', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('edited', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('builtin_rev', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_maintenance_tasks_code', 'maintenance_tasks', ['code'], unique=True)
    op.create_index('ix_maintenance_tasks_assignee_id', 'maintenance_tasks', ['assignee_id'])
    op.create_index('ix_maintenance_tasks_next_due', 'maintenance_tasks', ['next_due'])
    op.create_table(
        'maintenance_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('maintenance_tasks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=True),
        sa.Column('status', sa.String(10), nullable=False, server_default='done'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('source', sa.String(10), nullable=False, server_default='manual'),
        sa.Column('attachment_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('attachment_name', sa.String(255), nullable=False, server_default=''),
        sa.Column('attachment_type', sa.String(100), nullable=False, server_default=''),
        sa.Column('performed_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_maintenance_runs_task_id', 'maintenance_runs', ['task_id'])
    op.create_index('ix_maintenance_runs_created_at', 'maintenance_runs', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_maintenance_runs_created_at', 'maintenance_runs')
    op.drop_index('ix_maintenance_runs_task_id', 'maintenance_runs')
    op.drop_table('maintenance_runs')
    op.drop_index('ix_maintenance_tasks_next_due', 'maintenance_tasks')
    op.drop_index('ix_maintenance_tasks_assignee_id', 'maintenance_tasks')
    op.drop_index('ix_maintenance_tasks_code', 'maintenance_tasks')
    op.drop_table('maintenance_tasks')
