"""P21：圖號申請與預約

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-12 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None

DOC_TYPES = ('model_3d', 'drawing_2d', 'standard', 'form', 'catalog', 'other')


def upgrade() -> None:
    op.create_table(
        'number_rules',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('doc_types', sa.JSON(), nullable=False),
        sa.Column('segments', sa.JSON(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'number_counters',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rule_id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=64), nullable=False),
        sa.Column('next_value', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['rule_id'], ['number_rules.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rule_id', 'key'),
    )
    op.create_index(op.f('ix_number_counters_rule_id'), 'number_counters', ['rule_id'], unique=False)
    op.create_table(
        'number_reservations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('number', sa.String(length=32), nullable=False),
        sa.Column('rule_id', sa.Integer(), nullable=True),
        sa.Column('key', sa.String(length=64), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=True),
        sa.Column('doc_type', sa.Enum(*DOC_TYPES, name='doctype', native_enum=False, length=32), nullable=True),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=True),
        sa.Column('deliverable_id', sa.Integer(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('reserved', 'used', 'released', 'void', name='numberstatus', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column('reserved_by_id', sa.Integer(), nullable=False),
        sa.Column('reserved_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('extend_count', sa.Integer(), nullable=False),
        sa.Column('reminded_stage', sa.String(length=16), nullable=False),
        sa.Column('reminded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('used_document_id', sa.Integer(), nullable=True),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('released_by_id', sa.Integer(), nullable=True),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('release_note', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['rule_id'], ['number_rules.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['deliverable_id'], ['deliverables.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['reserved_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['used_document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['released_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    for col in ('number', 'rule_id', 'project_id', 'status', 'reserved_by_id', 'expires_at'):
        op.create_index(op.f(f'ix_number_reservations_{col}'), 'number_reservations', [col], unique=False)


def downgrade() -> None:
    for col in ('number', 'rule_id', 'project_id', 'status', 'reserved_by_id', 'expires_at'):
        op.drop_index(op.f(f'ix_number_reservations_{col}'), table_name='number_reservations')
    op.drop_table('number_reservations')
    op.drop_index(op.f('ix_number_counters_rule_id'), table_name='number_counters')
    op.drop_table('number_counters')
    op.drop_table('number_rules')
