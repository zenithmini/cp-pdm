"""P20：圖面審查意見（紅線標註）

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-11 22:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'markups',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=False),
        sa.Column('review_id', sa.Integer(), nullable=True),
        sa.Column('page', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('geometry', sa.JSON(), nullable=False),
        sa.Column('color', sa.String(length=16), nullable=False),
        sa.Column('comment', sa.Text(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('open', 'answered', 'closed', 'rejected', name='markupstatus', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column('author_id', sa.Integer(), nullable=False),
        sa.Column('closed_by_id', sa.Integer(), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id']),
        sa.ForeignKeyConstraint(['version_id'], ['document_versions.id']),
        sa.ForeignKeyConstraint(['review_id'], ['review_requests.id']),
        sa.ForeignKeyConstraint(['author_id'], ['users.id']),
        sa.ForeignKeyConstraint(['closed_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_markups_document_id'), 'markups', ['document_id'], unique=False)
    op.create_index(op.f('ix_markups_version_id'), 'markups', ['version_id'], unique=False)
    op.create_index(op.f('ix_markups_review_id'), 'markups', ['review_id'], unique=False)
    op.create_index(op.f('ix_markups_status'), 'markups', ['status'], unique=False)

    op.create_table(
        'markup_replies',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('markup_id', sa.Integer(), nullable=False),
        sa.Column('author_id', sa.Integer(), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('action', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['markup_id'], ['markups.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['author_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_markup_replies_markup_id'), 'markup_replies', ['markup_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_markup_replies_markup_id'), table_name='markup_replies')
    op.drop_table('markup_replies')
    op.drop_index(op.f('ix_markups_status'), table_name='markups')
    op.drop_index(op.f('ix_markups_review_id'), table_name='markups')
    op.drop_index(op.f('ix_markups_version_id'), table_name='markups')
    op.drop_index(op.f('ix_markups_document_id'), table_name='markups')
    op.drop_table('markups')
