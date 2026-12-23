"""P98 分度補償表產生：補償工作（ISO 230-2 實測 → 控制器螺距／背隙補償 → 寫入機台參數 → 再驗）。

Revision ID: 0079
Revises: 0078
"""

import sqlalchemy as sa

from alembic import op

revision = '0079'
down_revision = '0078'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'comp_jobs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(length=20), nullable=False, unique=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('source_test_id', sa.Integer(), sa.ForeignKey('precision_tests.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('source_item_id', sa.Integer(), sa.ForeignKey('precision_test_items.id', ondelete='SET NULL'), nullable=True),
        sa.Column('axis', sa.String(length=16), nullable=False, server_default='A'),
        sa.Column('controller', sa.String(length=12), nullable=False, server_default='fanuc'),
        sa.Column('settings', sa.JSON(), nullable=True),
        sa.Column('source', sa.JSON(), nullable=True),
        sa.Column('table', sa.JSON(), nullable=True),
        sa.Column('predicted', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False, server_default='draft'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('param_set_version', sa.Integer(), nullable=True),
        sa.Column('verify_test_id', sa.Integer(), sa.ForeignKey('precision_tests.id', ondelete='SET NULL'), nullable=True),
        sa.Column('written_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('written_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
    )
    with op.batch_alter_table('precision_tests') as b:
        b.add_column(sa.Column('comp_job_id', sa.Integer(), nullable=True))
        b.create_index('ix_precision_tests_comp_job_id', ['comp_job_id'])


def downgrade() -> None:
    with op.batch_alter_table('precision_tests') as b:
        b.drop_index('ix_precision_tests_comp_job_id')
        b.drop_column('comp_job_id')
    op.drop_table('comp_jobs')
