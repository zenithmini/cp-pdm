"""P69 說明中心：教學文章、圖片與閱讀紀錄。

Revision ID: 0055
Revises: 0054
"""

import sqlalchemy as sa

from alembic import op

revision = '0055'
down_revision = '0054'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'help_articles',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('slug', sa.String(64), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('category', sa.String(20), nullable=False, server_default='basics'),
        sa.Column('audience', sa.JSON(), nullable=True),
        sa.Column('paths', sa.JSON(), nullable=True),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('published', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('builtin', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('edited', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('builtin_rev', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_help_articles_slug', 'help_articles', ['slug'], unique=True)
    op.create_table(
        'help_images',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('key', sa.String(255), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('content_type', sa.String(100), nullable=False),
        sa.Column('size', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'help_reads',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('article_id', sa.Integer(), sa.ForeignKey('help_articles.id', ondelete='CASCADE'), nullable=False),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('user_id', 'article_id', name='uq_help_reads_user_article'),
    )
    op.create_index('ix_help_reads_user_id', 'help_reads', ['user_id'])
    op.create_index('ix_help_reads_article_id', 'help_reads', ['article_id'])


def downgrade() -> None:
    op.drop_index('ix_help_reads_article_id', 'help_reads')
    op.drop_index('ix_help_reads_user_id', 'help_reads')
    op.drop_table('help_reads')
    op.drop_table('help_images')
    op.drop_index('ix_help_articles_slug', 'help_articles')
    op.drop_table('help_articles')
