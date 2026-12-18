"""P58 標準件規格化：分類命名樣板、標準系列、解析樣式；外購件標準狀態。

Revision ID: 0050
Revises: 0049
"""

import sqlalchemy as sa

from alembic import op

revision = '0050'
down_revision = '0049'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('part_classes') as b:
        b.add_column(sa.Column('code', sa.String(32), nullable=False, server_default=''))
        b.add_column(sa.Column('name_template', sa.String(200), nullable=False, server_default=''))
        b.add_column(sa.Column('model_template', sa.String(200), nullable=False, server_default=''))
        b.add_column(sa.Column('series', sa.JSON(), nullable=True))
        b.add_column(sa.Column('parse_patterns', sa.JSON(), nullable=True))
        b.add_column(sa.Column('keywords', sa.String(255), nullable=False, server_default=''))
        b.add_column(sa.Column('is_builtin', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('purchased_parts') as b:
        b.add_column(sa.Column('std_status', sa.String(16), nullable=False, server_default='unchecked'))
        b.add_column(sa.Column('std_reason', sa.Text(), nullable=False, server_default=''))
        b.create_index('ix_purchased_parts_std_status', ['std_status'])


def downgrade() -> None:
    with op.batch_alter_table('purchased_parts') as b:
        b.drop_index('ix_purchased_parts_std_status')
        b.drop_column('std_reason')
        b.drop_column('std_status')
    with op.batch_alter_table('part_classes') as b:
        for c in ('is_builtin', 'keywords', 'parse_patterns', 'series', 'model_template', 'name_template', 'code'):
            b.drop_column(c)
