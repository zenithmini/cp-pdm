"""P92 新進工程師訓練：學習路徑、學員訓練、AI 草擬題目。

Revision ID: 0074
Revises: 0073
"""

import sqlalchemy as sa

from alembic import op

revision = '0074'
down_revision = '0073'
branch_labels = None
depends_on = None


def _user(name: str, cascade: str = 'SET NULL'):
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete=cascade), nullable=cascade == 'SET NULL')


def upgrade() -> None:
    op.create_table(
        'training_paths',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('audience', sa.String(100), nullable=False, server_default=''),
        sa.Column('stages', sa.JSON(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'training_enrollments',
        sa.Column('id', sa.Integer(), primary_key=True),
        _user('user_id', 'CASCADE'),
        sa.Column('path_id', sa.Integer(), sa.ForeignKey('training_paths.id', ondelete='SET NULL'), nullable=True),
        sa.Column('path_name', sa.String(100), nullable=False, server_default=''),
        sa.Column('path_snapshot', sa.JSON(), nullable=False),
        _user('mentor_id'),
        _user('manager_id'),
        sa.Column('start_on', sa.Date(), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.Column('progress', sa.JSON(), nullable=False),
        sa.Column('quiz', sa.JSON(), nullable=False),
        sa.Column('stage_signoff', sa.JSON(), nullable=False),
        sa.Column('final_signoff', sa.JSON(), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('user_id', 'path_id', 'mentor_id', 'status'):
        op.create_index(f'ix_training_enrollments_{col}', 'training_enrollments', [col])
    op.create_table(
        'training_quiz_drafts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('path_id', sa.Integer(), sa.ForeignKey('training_paths.id', ondelete='CASCADE'), nullable=False),
        sa.Column('stage_key', sa.String(32), nullable=False, server_default=''),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(32), nullable=False, server_default=''),
        sa.Column('model', sa.String(100), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='draft'),
        sa.Column('applied', sa.JSON(), nullable=True),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('path_id', 'status'):
        op.create_index(f'ix_training_quiz_drafts_{col}', 'training_quiz_drafts', [col])


def downgrade() -> None:
    for col in ('path_id', 'status'):
        op.drop_index(f'ix_training_quiz_drafts_{col}', 'training_quiz_drafts')
    op.drop_table('training_quiz_drafts')
    for col in ('user_id', 'path_id', 'mentor_id', 'status'):
        op.drop_index(f'ix_training_enrollments_{col}', 'training_enrollments')
    op.drop_table('training_enrollments')
    op.drop_table('training_paths')
