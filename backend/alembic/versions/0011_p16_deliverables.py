"""P16：專案交付清單

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-11 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'deliverables',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.Column('milestone', sa.String(length=100), nullable=False),
        sa.Column('doc_number', sa.String(length=64), nullable=False),
        sa.Column(
            'doc_type',
            sa.Enum('model_3d', 'drawing_2d', 'standard', 'form', 'catalog', 'other', name='doctype', native_enum=False, length=32),
            nullable=True,
        ),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('document_id', sa.Integer(), nullable=True),
        sa.Column('waived', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('reminded_stage', sa.String(length=16), server_default='', nullable=False),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id']),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_deliverables_project_id'), 'deliverables', ['project_id'], unique=False)
    op.create_index(op.f('ix_deliverables_doc_number'), 'deliverables', ['doc_number'], unique=False)
    op.create_index(op.f('ix_deliverables_owner_id'), 'deliverables', ['owner_id'], unique=False)
    op.create_index(op.f('ix_deliverables_document_id'), 'deliverables', ['document_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_deliverables_document_id'), table_name='deliverables')
    op.drop_index(op.f('ix_deliverables_owner_id'), table_name='deliverables')
    op.drop_index(op.f('ix_deliverables_doc_number'), table_name='deliverables')
    op.drop_index(op.f('ix_deliverables_project_id'), table_name='deliverables')
    op.drop_table('deliverables')
