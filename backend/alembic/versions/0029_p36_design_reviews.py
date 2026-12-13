"""P36：設計審查會議與待辦

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-13 20:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0029'
down_revision = '0028'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'design_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('stage', sa.String(16), nullable=False, server_default='other'),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('held_on', sa.Date(), nullable=True),
        sa.Column('location', sa.String(100), nullable=False, server_default=''),
        sa.Column('chair_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('external_attendees', sa.Text(), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='planned'),
        sa.Column('conclusion', sa.String(16), nullable=False, server_default=''),
        sa.Column('minutes', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'project_id', 'stage', 'status'):
        op.create_index(f'ix_design_reviews_{col}', 'design_reviews', [col])
    op.create_table(
        'design_review_attendees',
        sa.Column('review_id', sa.Integer(), sa.ForeignKey('design_reviews.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
    )
    op.create_index('ix_design_review_attendees_user_id', 'design_review_attendees', ['user_id'])
    op.create_table(
        'design_review_documents',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('review_id', sa.Integer(), sa.ForeignKey('design_reviews.id', ondelete='CASCADE'), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('revision', sa.String(8), nullable=False, server_default=''),
        sa.UniqueConstraint('review_id', 'document_id'),
    )
    op.create_index('ix_design_review_documents_review_id', 'design_review_documents', ['review_id'])
    op.create_index('ix_design_review_documents_document_id', 'design_review_documents', ['document_id'])
    op.create_table(
        'design_review_actions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('review_id', sa.Integer(), sa.ForeignKey('design_reviews.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('detail', sa.Text(), nullable=False, server_default=''),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('severity', sa.String(16), nullable=False, server_default='normal'),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),
        sa.Column('resolution', sa.Text(), nullable=False, server_default=''),
        sa.Column('closed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('review_id', 'owner_id', 'due_date', 'document_id', 'status'):
        op.create_index(f'ix_design_review_actions_{col}', 'design_review_actions', [col])


def downgrade() -> None:
    op.drop_table('design_review_actions')
    op.drop_table('design_review_documents')
    op.drop_table('design_review_attendees')
    op.drop_table('design_reviews')
