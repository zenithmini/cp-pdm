"""P75 組立作業指導書與組裝紀錄。

Revision ID: 0059
Revises: 0058
"""

import sqlalchemy as sa

from alembic import op

revision = '0059'
down_revision = '0058'
branch_labels = None
depends_on = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


def upgrade() -> None:
    op.create_table(
        'work_instructions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('rev', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('status', sa.String(10), nullable=False, server_default='draft'),
        sa.Column('based_on_revision', sa.String(8), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('created_by_id'),
        _user('released_by_id'),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('number', 'rev', name='uq_work_instructions_number_rev'),
    )
    op.create_index('ix_work_instructions_number', 'work_instructions', ['number'])
    op.create_index('ix_work_instructions_document_id', 'work_instructions', ['document_id'])
    op.create_index('ix_work_instructions_status', 'work_instructions', ['status'])

    op.create_table(
        'work_instruction_steps',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('wi_id', sa.Integer(), sa.ForeignKey('work_instructions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('caution', sa.Text(), nullable=False, server_default=''),
        sa.Column('tools', sa.Text(), nullable=False, server_default=''),
        sa.Column('parts', sa.Text(), nullable=False, server_default=''),
        sa.Column('image_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('image_w', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('image_h', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('checks', sa.JSON(), nullable=False),
    )
    op.create_index('ix_work_instruction_steps_wi_id', 'work_instruction_steps', ['wi_id'])

    op.create_table(
        'assembly_records',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False),
        sa.Column('wi_id', sa.Integer(), sa.ForeignKey('work_instructions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(12), nullable=False, server_default='in_progress'),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        _user('started_by_id'),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        _user('completed_by_id'),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deviation_note', sa.Text(), nullable=False, server_default=''),
        _user('deviation_by_id'),
        sa.UniqueConstraint('machine_id', 'document_id', name='uq_assembly_records_machine_doc'),
    )
    op.create_index('ix_assembly_records_number', 'assembly_records', ['number'], unique=True)
    for col in ('machine_id', 'wi_id', 'document_id', 'status', 'started_by_id'):
        op.create_index(f'ix_assembly_records_{col}', 'assembly_records', [col])

    op.create_table(
        'assembly_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('record_id', sa.Integer(), sa.ForeignKey('assembly_records.id', ondelete='CASCADE'), nullable=False),
        sa.Column('step_seq', sa.Integer(), nullable=False),
        sa.Column('check_key', sa.String(40), nullable=False),
        sa.Column('value', sa.Float(), nullable=True),
        sa.Column('text', sa.Text(), nullable=False, server_default=''),
        sa.Column('result', sa.String(8), nullable=False, server_default=''),
        sa.Column('photo_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        _user('by_id'),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('record_id', 'step_seq', 'check_key', name='uq_assembly_entries_key'),
    )
    op.create_index('ix_assembly_entries_record_id', 'assembly_entries', ['record_id'])


def downgrade() -> None:
    op.drop_table('assembly_entries')
    op.drop_table('assembly_records')
    op.drop_table('work_instruction_steps')
    op.drop_table('work_instructions')
