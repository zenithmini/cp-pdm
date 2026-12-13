"""P34：設計計算書（文件類型 calculation、計算資料、計算書與零件／組立的關聯）

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-13 18:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0028'
down_revision = '0027'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 文件類型欄位是字串（native_enum=False），新增 calculation 不用改結構
    op.create_table(
        'calc_sheets',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False, server_default='other'),
        sa.Column('summary', sa.Text(), nullable=False, server_default=''),
        sa.Column('results', sa.JSON(), nullable=True),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_calc_sheets_document_id', 'calc_sheets', ['document_id'], unique=True)
    op.create_index('ix_calc_sheets_kind', 'calc_sheets', ['kind'])
    op.create_table(
        'calc_links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('calc_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('target_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('checked_revision', sa.String(8), nullable=True),
        sa.Column('checked_calc_revision', sa.String(8), nullable=True),
        sa.Column('checked_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('calc_document_id', 'target_document_id', name='uq_calc_links_pair'),
    )
    op.create_index('ix_calc_links_calc_document_id', 'calc_links', ['calc_document_id'])
    op.create_index('ix_calc_links_target_document_id', 'calc_links', ['target_document_id'])


def downgrade() -> None:
    op.drop_table('calc_links')
    op.drop_table('calc_sheets')
    # 降版前的系統不認得 calculation 類型，改成「其他」
    op.execute("UPDATE documents SET doc_type = 'other' WHERE doc_type = 'calculation'")
