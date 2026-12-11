"""P23：圖面標題欄自動檢查

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-14 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'titleblock_checks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('method', sa.String(length=16), nullable=False),
        sa.Column('expected_number', sa.String(length=64), nullable=False),
        sa.Column('expected_title', sa.String(length=255), nullable=False),
        sa.Column('findings', sa.JSON(), nullable=False),
        sa.Column('ai_data', sa.JSON(), nullable=True),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ignored_by_id', sa.Integer(), nullable=True),
        sa.Column('ignored_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ignore_reason', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['version_id'], ['document_versions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['ignored_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('version_id'),
    )
    op.create_index('ix_titleblock_checks_document_id', 'titleblock_checks', ['document_id'])
    op.create_index('ix_titleblock_checks_status', 'titleblock_checks', ['status'])


def downgrade() -> None:
    op.drop_index('ix_titleblock_checks_status', table_name='titleblock_checks')
    op.drop_index('ix_titleblock_checks_document_id', table_name='titleblock_checks')
    op.drop_table('titleblock_checks')
