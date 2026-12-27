"""P108 匯入舊專案管理系統：專案狀態、工作附件、匯入紀錄與封存。

Revision ID: 0088
Revises: 0087
"""

import sqlalchemy as sa

from alembic import op

revision = '0088'
down_revision = '0087'
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'))


def upgrade() -> None:
    op.add_column('projects', sa.Column('status', sa.String(8), nullable=False, server_default='active'))
    op.create_index('ix_projects_status', 'projects', ['status'])
    op.create_table(
        'work_task_files',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('work_tasks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(255), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('ctype', sa.String(100), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False),
        _user('by_id'),
        sa.Column('at', TS, nullable=False),
    )
    op.create_index('ix_work_task_files_task_id', 'work_task_files', ['task_id'])
    op.create_table(
        'legacy_imports',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('purpose', sa.String(8), nullable=False),
        sa.Column('source', sa.String(8), nullable=False),
        sa.Column('path', sa.String(500), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('mode', sa.String(8), nullable=False),
        sa.Column('core_done', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('progress', sa.Integer(), nullable=False),
        sa.Column('total', sa.Integer(), nullable=False),
        sa.Column('beat_at', TS, nullable=False),
        sa.Column('summary', sa.JSON(), nullable=False),
        sa.Column('created', sa.JSON(), nullable=False),
        _user('created_by_id'),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('finished_at', TS),
    )
    op.create_index('ix_legacy_imports_status', 'legacy_imports', ['status'])
    op.create_table(
        'legacy_rows',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('import_id', sa.Integer(), sa.ForeignKey('legacy_imports.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(12), nullable=False),
        sa.Column('legacy_id', sa.String(100), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('parent_id', sa.String(100), nullable=False),
        sa.Column('owner_id', sa.String(100), nullable=False),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('status', sa.String(32), nullable=False),
        sa.Column('day', sa.Date()),
        sa.Column('body', sa.JSON(), nullable=False),
        sa.Column('search_text', sa.Text(), nullable=False),
        sa.Column('action', sa.String(8), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('problem', sa.Text(), nullable=False),
        sa.Column('notes', sa.JSON(), nullable=False),
        sa.Column('result', sa.String(8), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('target_type', sa.String(16), nullable=False),
        sa.Column('target_id', sa.Integer()),
        sa.Column('file_key', sa.String(255), nullable=False),
        sa.UniqueConstraint('import_id', 'kind', 'legacy_id', name='uq_legacy_row'),
    )
    for col in ('import_id', 'kind', 'legacy_id', 'parent_id', 'owner_id', 'day', 'action', 'result'):
        op.create_index(f'ix_legacy_rows_{col}', 'legacy_rows', [col])
    op.create_table(
        'legacy_choices',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(12), nullable=False),
        sa.Column('legacy_id', sa.String(100), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        _user('updated_by_id'),
        sa.Column('updated_at', TS, nullable=False),
        sa.UniqueConstraint('kind', 'legacy_id', name='uq_legacy_choice'),
    )


def downgrade() -> None:
    op.drop_table('legacy_choices')
    op.drop_table('legacy_rows')
    op.drop_table('legacy_imports')
    op.drop_table('work_task_files')
    op.drop_index('ix_projects_status', table_name='projects')
    op.drop_column('projects', 'status')
