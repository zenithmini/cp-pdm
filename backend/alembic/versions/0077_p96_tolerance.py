"""P96 公差疊加分析強化：幾何公差、一般公差、分佈與 Cpk、SPC、調整項、熱膨脹、蒙地卡羅、範本與計算書。

Revision ID: 0077
Revises: 0076
"""

import sqlalchemy as sa

from alembic import op

revision = '0077'
down_revision = '0076'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tolerance_stack_items') as b:
        b.add_column(sa.Column('kind', sa.String(length=12), nullable=False, server_default='dim'))
        b.add_column(sa.Column('gdt_type', sa.String(length=20), nullable=False, server_default=''))
        b.add_column(sa.Column('gdt_value', sa.Float(), nullable=True))
        b.add_column(sa.Column('general_class', sa.String(length=2), nullable=False, server_default=''))
        b.add_column(sa.Column('dist', sa.String(length=12), nullable=False, server_default='normal'))
        b.add_column(sa.Column('cpk', sa.Float(), nullable=False, server_default='1'))
        b.add_column(sa.Column('mean_shift', sa.Float(), nullable=False, server_default='0'))
        b.add_column(sa.Column('spc_id', sa.Integer(), nullable=True))
        b.add_column(sa.Column('adjust', sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column('cost_grade', sa.Integer(), nullable=False, server_default='2'))
        b.add_column(sa.Column('alpha', sa.Float(), nullable=True))
        b.create_foreign_key('fk_ts_items_spc', 'spc_characteristics', ['spc_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('tolerance_stacks') as b:
        b.add_column(sa.Column('template', sa.String(length=32), nullable=False, server_default=''))
        b.add_column(sa.Column('delta_t', sa.Float(), nullable=True))
        b.add_column(sa.Column('mc_runs', sa.Integer(), nullable=False, server_default='100000'))
        b.add_column(sa.Column('mc_seed', sa.Integer(), nullable=False, server_default='1'))
        b.add_column(sa.Column('mc_result', sa.JSON(), nullable=True))
        b.add_column(sa.Column('shim', sa.JSON(), nullable=True))
        b.add_column(sa.Column('calc_document_id', sa.Integer(), nullable=True))
        b.create_foreign_key('fk_tolerance_stacks_calc_document', 'documents', ['calc_document_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    with op.batch_alter_table('tolerance_stacks') as b:
        b.drop_constraint('fk_tolerance_stacks_calc_document', type_='foreignkey')
        for c in ('calc_document_id', 'shim', 'mc_result', 'mc_seed', 'mc_runs', 'delta_t', 'template'):
            b.drop_column(c)
    with op.batch_alter_table('tolerance_stack_items') as b:
        b.drop_constraint('fk_ts_items_spc', type_='foreignkey')
        for c in ('alpha', 'cost_grade', 'adjust', 'spc_id', 'mean_shift', 'cpk', 'dist', 'general_class', 'gdt_value', 'gdt_type', 'kind'):
            b.drop_column(c)
