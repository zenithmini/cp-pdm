"""P104 職務權限：群組記錄各模組的權限等級。

Revision ID: 0084
Revises: 0083
"""

import sqlalchemy as sa

from alembic import op

revision = '0084'
down_revision = '0083'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('groups') as t:
        t.add_column(sa.Column('permissions', sa.JSON(), nullable=False, server_default='{}'))


def downgrade() -> None:
    with op.batch_alter_table('groups') as t:
        t.drop_column('permissions')
