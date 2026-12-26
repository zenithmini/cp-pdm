"""P106 工作行事曆、請假、加班規劃、週報，ECR 變更前後內容。

Revision ID: 0086
Revises: 0085
"""

import sqlalchemy as sa

from alembic import op

revision = '0086'
down_revision = '0085'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'calendar_days',
        sa.Column('day', sa.Date(), primary_key=True),
        sa.Column('kind', sa.String(8), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
    )
    op.create_table(
        'leave_days',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('part', sa.String(4), nullable=False),
        sa.UniqueConstraint('user_id', 'day', name='uq_leave_day'),
    )
    op.create_table(
        'overtimes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('start_at', sa.DateTime(), nullable=False),
        sa.Column('end_at', sa.DateTime(), nullable=False),
        sa.Column('break_minutes', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL')),
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', ondelete='SET NULL')),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('decided_at', sa.DateTime(timezone=True)),
        sa.Column('reject_reason', sa.Text(), nullable=False),
        sa.Column('reminded_on', sa.Date()),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'weekly_reports',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('target', sa.String(16), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE')),
        sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('cutoff', sa.DateTime(timezone=True), nullable=False),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('automatic', sa.Boolean(), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('manager_note', sa.Text(), nullable=False),
        sa.Column('status', sa.String(8), nullable=False),
        sa.Column('finalized_by_id', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('finalized_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('target', 'cutoff', name='uq_weekly_report'),
    )
    for table, cols in INDEXES.items():
        for c in cols:
            op.create_index(f'ix_{table}_{c}', table, [c])
    with op.batch_alter_table('change_requests') as t:
        t.add_column(sa.Column('before_text', sa.Text(), nullable=False, server_default=''))
        t.add_column(sa.Column('after_text', sa.Text(), nullable=False, server_default=''))


INDEXES = {
    'leave_days': ('user_id', 'day'),
    'overtimes': ('user_id', 'start_at', 'project_id', 'task_id', 'status'),
    'weekly_reports': ('target', 'user_id', 'cutoff', 'status'),
}


def downgrade() -> None:
    with op.batch_alter_table('change_requests') as t:
        t.drop_column('after_text')
        t.drop_column('before_text')
    for table in ('weekly_reports', 'overtimes', 'leave_days', 'calendar_days'):
        op.drop_table(table)
