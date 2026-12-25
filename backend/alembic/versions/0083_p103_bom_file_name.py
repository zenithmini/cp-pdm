"""P103 BOM 行記錄組合件實際參照的檔名。

Revision ID: 0083
Revises: 0082
"""

import sqlalchemy as sa

from alembic import op

revision = '0083'
down_revision = '0082'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('bom_lines') as t:
        t.add_column(sa.Column('file_name', sa.String(length=255), nullable=False, server_default=''))


def downgrade() -> None:
    with op.batch_alter_table('bom_lines') as t:
        t.drop_column('file_name')
