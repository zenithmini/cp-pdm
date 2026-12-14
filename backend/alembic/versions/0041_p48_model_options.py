"""P48：機種選配 BOM

Revision ID: 0041
Revises: 0040
Create Date: 2027-01-10 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0041'
down_revision = '0040'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('machines') as b:
        b.add_column(sa.Column('options', sa.JSON(), nullable=True))
        b.add_column(sa.Column('options_snapshot', sa.JSON(), nullable=True))

    op.create_table(
        'option_groups',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('code', sa.String(32), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('mode', sa.String(8), nullable=False, server_default='single'),
        sa.Column('required', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('model_document_id', 'code', name='uq_option_group_code'),
    )
    op.create_index('ix_option_groups_model_document_id', 'option_groups', ['model_document_id'])

    op.create_table(
        'option_values',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('group_id', sa.Integer(), sa.ForeignKey('option_groups.id', ondelete='CASCADE'), nullable=False),
        sa.Column('code', sa.String(32), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.UniqueConstraint('group_id', 'code', name='uq_option_value_code'),
    )
    op.create_index('ix_option_values_group_id', 'option_values', ['group_id'])

    op.create_table(
        'option_items',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('value_id', sa.Integer(), sa.ForeignKey('option_values.id', ondelete='CASCADE'), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='CASCADE'), nullable=True),
        sa.Column('quantity_override', sa.Float(), nullable=True),
    )
    for col in ('value_id', 'document_id', 'part_id'):
        op.create_index(f'ix_option_items_{col}', 'option_items', [col])

    op.create_table(
        'option_rules',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('value_id', sa.Integer(), sa.ForeignKey('option_values.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(8), nullable=False),
        sa.Column('target_value_id', sa.Integer(), sa.ForeignKey('option_values.id', ondelete='CASCADE'), nullable=False),
        sa.Column('note', sa.String(500), nullable=False, server_default=''),
    )
    for col in ('value_id', 'target_value_id'):
        op.create_index(f'ix_option_rules_{col}', 'option_rules', [col])


def downgrade() -> None:
    for col in ('value_id', 'target_value_id'):
        op.drop_index(f'ix_option_rules_{col}', 'option_rules')
    op.drop_table('option_rules')
    for col in ('value_id', 'document_id', 'part_id'):
        op.drop_index(f'ix_option_items_{col}', 'option_items')
    op.drop_table('option_items')
    op.drop_index('ix_option_values_group_id', 'option_values')
    op.drop_table('option_values')
    op.drop_index('ix_option_groups_model_document_id', 'option_groups')
    op.drop_table('option_groups')
    with op.batch_alter_table('machines') as b:
        b.drop_column('options_snapshot')
        b.drop_column('options')
