"""P32：設計經驗庫與送審檢查表

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-13 14:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'lessons',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('problem', sa.Text(), nullable=False, server_default=''),
        sa.Column('cause', sa.Text(), nullable=False, server_default=''),
        sa.Column('recommendation', sa.Text(), nullable=False, server_default=''),
        sa.Column('severity', sa.String(16), nullable=False, server_default='important'),
        sa.Column('tags', sa.JSON(), nullable=True),
        sa.Column('doc_types', sa.JSON(), nullable=True),
        sa.Column('category_id', sa.Integer(), sa.ForeignKey('categories.id', ondelete='SET NULL'), nullable=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.Column('source_type', sa.String(16), nullable=False, server_default='manual'),
        sa.Column('source_id', sa.Integer(), nullable=True),
        sa.Column('source_label', sa.String(100), nullable=False, server_default=''),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    for col in ('number', 'severity', 'status'):
        op.create_index(f'ix_lessons_{col}', 'lessons', [col])
    op.create_table(
        'lesson_documents',
        sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('lessons.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), primary_key=True),
    )
    op.create_index('ix_lesson_documents_document_id', 'lesson_documents', ['document_id'])
    op.create_table(
        'checklists',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, server_default=''),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('doc_types', sa.JSON(), nullable=True),
        sa.Column('category_id', sa.Integer(), sa.ForeignKey('categories.id', ondelete='SET NULL'), nullable=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'checklist_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('checklist_id', sa.Integer(), sa.ForeignKey('checklists.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('text', sa.Text(), nullable=False, server_default=''),
    )
    op.create_index('ix_checklist_items_checklist_id', 'checklist_items', ['checklist_id'])
    with op.batch_alter_table('review_requests') as batch:
        batch.add_column(sa.Column('checklist', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('review_requests') as batch:
        batch.drop_column('checklist')
    op.drop_table('checklist_items')
    op.drop_table('checklists')
    op.drop_table('lesson_documents')
    op.drop_table('lessons')
