"""P12：檔案內容（每頁文字、OCR）

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-10 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'version_pages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=False),
        sa.Column('page', sa.Integer(), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('ocr', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['version_id'], ['document_versions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_version_pages_version_id'), 'version_pages', ['version_id'], unique=False)
    with op.batch_alter_table('document_versions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('content_status', sa.String(length=16), server_default='', nullable=False))
        batch_op.add_column(sa.Column('content_pages', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('ocr_pages', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('content_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('document_versions', schema=None) as batch_op:
        batch_op.drop_column('content_at')
        batch_op.drop_column('ocr_pages')
        batch_op.drop_column('content_pages')
        batch_op.drop_column('content_status')
    op.drop_index(op.f('ix_version_pages_version_id'), table_name='version_pages')
    op.drop_table('version_pages')
