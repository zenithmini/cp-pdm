"""P89 線上系統更新紀錄。

Revision ID: 0071
Revises: 0070
"""

import sqlalchemy as sa

from alembic import op

revision = '0071'
down_revision = '0070'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'system_updates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('source', sa.String(16), nullable=False, server_default='package'),
        sa.Column('from_version', sa.String(32), nullable=False, server_default=''),
        sa.Column('to_version', sa.String(32), nullable=False, server_default=''),
        sa.Column('commit', sa.String(64), nullable=False, server_default=''),
        sa.Column('package_name', sa.String(200), nullable=False, server_default=''),
        sa.Column('sha256', sa.String(64), nullable=False, server_default=''),
        sa.Column('size', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('has_images', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('notes', sa.Text(), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='validated', index=True),
        sa.Column('steps', sa.JSON(), nullable=False),
        sa.Column('log', sa.Text(), nullable=False, server_default=''),
        sa.Column('error', sa.Text(), nullable=False, server_default=''),
        sa.Column('notice_minutes', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('requested_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('queued_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('system_updates')
