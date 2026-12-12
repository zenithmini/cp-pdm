"""P31：紙本圖登記、回收與正本借閱

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-13 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'paper_copies',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id'), nullable=False),
        sa.Column('version_id', sa.Integer(), sa.ForeignKey('document_versions.id'), nullable=False),
        sa.Column('copies', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('holder_name', sa.String(200), nullable=False, server_default=''),
        sa.Column('holder_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('recipient_id', sa.Integer(), sa.ForeignKey('recipients.id'), nullable=True),
        sa.Column('location', sa.String(200), nullable=False, server_default=''),
        sa.Column('kind', sa.String(16), nullable=False, server_default='issued'),
        sa.Column('transmittal_id', sa.Integer(), sa.ForeignKey('transmittals.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.Column('recall_reason', sa.String(32), nullable=False, server_default=''),
        sa.Column('recalled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('recall_due', sa.Date(), nullable=True),
        sa.Column('returned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('returned_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('return_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'document_id', 'kind', 'transmittal_id', 'status'):
        op.create_index(f'ix_paper_copies_{col}', 'paper_copies', [col])
    op.create_table(
        'paper_loans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('copy_id', sa.Integer(), sa.ForeignKey('paper_copies.id', ondelete='CASCADE'), nullable=False),
        sa.Column('borrower_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('borrower_name', sa.String(100), nullable=False, server_default=''),
        sa.Column('borrowed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=False),
        sa.Column('returned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('received_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
    )
    op.create_index('ix_paper_loans_copy_id', 'paper_loans', ['copy_id'])
    op.create_index('ix_paper_loans_borrower_user_id', 'paper_loans', ['borrower_user_id'])


def downgrade() -> None:
    op.drop_table('paper_loans')
    op.drop_table('paper_copies')
