"""P17：發圖單與收件單位

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-11 14:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'recipients',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('contact', sa.String(length=100), nullable=False),
        sa.Column('email', sa.String(length=200), nullable=False),
        sa.Column('phone', sa.String(length=50), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'transmittals',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('number', sa.String(length=32), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=True),
        sa.Column('recipient_id', sa.Integer(), nullable=True),
        sa.Column('recipient_name', sa.String(length=200), nullable=False),
        sa.Column('recipient_contact', sa.String(length=100), nullable=False),
        sa.Column(
            'purpose',
            sa.Enum('for_approval', 'for_construction', 'for_reference', 'for_quotation', name='transmittalpurpose', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column('subject', sa.String(length=255), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('file_format', sa.String(length=16), nullable=False),
        sa.Column('stamp', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('reply_due', sa.Date(), nullable=True),
        sa.Column(
            'status',
            sa.Enum('draft', 'issued', 'replied', 'cancelled', name='transmittalstatus', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column('issued_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('issued_by_id', sa.Integer(), nullable=True),
        sa.Column('reply_code', sa.String(length=4), server_default='', nullable=False),
        sa.Column('reply_on', sa.Date(), nullable=True),
        sa.Column('reply_note', sa.Text(), nullable=False),
        sa.Column('reply_file_id', sa.Integer(), nullable=True),
        sa.Column('reply_filename', sa.String(length=255), server_default='', nullable=False),
        sa.Column('replied_by_id', sa.Integer(), nullable=True),
        sa.Column('cancel_reason', sa.Text(), nullable=False),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['recipient_id'], ['recipients.id']),
        sa.ForeignKeyConstraint(['issued_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['replied_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['reply_file_id'], ['file_objects.id']),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_transmittals_number'), 'transmittals', ['number'], unique=False)
    op.create_index(op.f('ix_transmittals_project_id'), 'transmittals', ['project_id'], unique=False)
    op.create_index(op.f('ix_transmittals_recipient_id'), 'transmittals', ['recipient_id'], unique=False)
    op.create_index(op.f('ix_transmittals_status'), 'transmittals', ['status'], unique=False)
    op.create_table(
        'transmittal_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('transmittal_id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=False),
        sa.Column('copies', sa.Integer(), nullable=False),
        sa.Column('note', sa.String(length=255), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['transmittal_id'], ['transmittals.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id']),
        sa.ForeignKeyConstraint(['version_id'], ['document_versions.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('transmittal_id', 'document_id'),
    )
    op.create_index(op.f('ix_transmittal_items_transmittal_id'), 'transmittal_items', ['transmittal_id'], unique=False)
    op.create_index(op.f('ix_transmittal_items_document_id'), 'transmittal_items', ['document_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_transmittal_items_document_id'), table_name='transmittal_items')
    op.drop_index(op.f('ix_transmittal_items_transmittal_id'), table_name='transmittal_items')
    op.drop_table('transmittal_items')
    for name in ('status', 'recipient_id', 'project_id', 'number'):
        op.drop_index(op.f(f'ix_transmittals_{name}'), table_name='transmittals')
    op.drop_table('transmittals')
    op.drop_table('recipients')
