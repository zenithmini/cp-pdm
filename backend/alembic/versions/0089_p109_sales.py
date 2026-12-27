"""P109 業務需求單、訂單與交期；新增「需求單與訂單」模組權限。

Revision ID: 0089
Revises: 0088
"""

import sqlalchemy as sa

from alembic import op

revision = '0089'
down_revision = '0088'
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
GROUPS = sa.table('groups', sa.column('id', sa.Integer), sa.column('permissions', sa.JSON))


def _ref(name: str, target: str, ondelete: str | None = 'SET NULL', nullable: bool = True, unique: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey(f'{target}.id', ondelete=ondelete), nullable=nullable, unique=unique)


def level(perms: dict) -> str:
    """沿用各職務現有的權限：管理專案的看全部並派工，編輯專案或詢價的可以開單與登錄。"""
    if perms.get('projects') == 'manage' or perms.get('inquiry') == 'manage':
        return 'manage'
    if perms.get('projects') == 'edit' or perms.get('inquiry') == 'edit':
        return 'edit'
    return 'view' if perms.get('inquiry') == 'view' else ''


def upgrade() -> None:
    op.create_table(
        'sales_orders',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(64), nullable=False),
        sa.Column('customer', sa.String(200), nullable=False),
        _ref('sales_id', 'users'),
        sa.Column('ordered_on', sa.Date(), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=False),
        sa.Column('expected_on', sa.Date()),
        sa.Column('design_need', sa.String(8), nullable=False),
        sa.Column('special', sa.Text(), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('shipped_on', sa.Date()),
        sa.Column('check_status', sa.String(8), nullable=False),
        sa.Column('check_note', sa.Text(), nullable=False),
        _ref('inquiry_id', 'inquiries'),
        _ref('project_id', 'projects'),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        _ref('created_by_id', 'users'),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('updated_at', TS, nullable=False),
    )
    op.create_index('ix_sales_orders_number', 'sales_orders', ['number'], unique=True)
    for col in ('customer', 'sales_id', 'due_on', 'status', 'inquiry_id', 'project_id'):
        op.create_index(f'ix_sales_orders_{col}', 'sales_orders', [col])
    op.create_table(
        'sales_order_lines',
        sa.Column('id', sa.Integer(), primary_key=True),
        _ref('order_id', 'sales_orders', 'CASCADE', nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('model', sa.String(200), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('accessory', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('spec', sa.Text(), nullable=False),
        sa.Column('part_no', sa.String(200), nullable=False),
        _ref('document_id', 'documents'),
    )
    op.create_index('ix_sales_order_lines_order_id', 'sales_order_lines', ['order_id'])
    op.create_table(
        'sales_order_stages',
        sa.Column('id', sa.Integer(), primary_key=True),
        _ref('order_id', 'sales_orders', 'CASCADE', nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(12), nullable=False),
        sa.Column('planned_on', sa.Date()),
        sa.Column('fixed', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('done_on', sa.Date()),
        sa.Column('note', sa.Text(), nullable=False),
        _ref('updated_by_id', 'users'),
        sa.Column('updated_at', TS),
        sa.UniqueConstraint('order_id', 'key', name='uq_sales_order_stage'),
    )
    op.create_index('ix_sales_order_stages_order_id', 'sales_order_stages', ['order_id'])
    op.create_table(
        'sales_requests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('kind', sa.String(50), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('customer', sa.String(200), nullable=False),
        sa.Column('wanted_on', sa.Date(), nullable=False),
        sa.Column('promised_on', sa.Date()),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        _ref('requester_id', 'users', None, nullable=False),
        _ref('created_by_id', 'users'),
        _ref('task_id', 'work_tasks', unique=True),
        _ref('order_id', 'sales_orders'),
        _ref('inquiry_id', 'inquiries'),
        sa.Column('finished_at', TS),
        sa.Column('closed_at', TS),
        sa.Column('auto_closed', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('reminded_on', sa.Date()),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('updated_at', TS, nullable=False),
    )
    op.create_index('ix_sales_requests_number', 'sales_requests', ['number'], unique=True)
    for col in ('customer', 'status', 'requester_id', 'order_id', 'inquiry_id'):
        op.create_index(f'ix_sales_requests_{col}', 'sales_requests', [col])
    op.create_table(
        'sales_files',
        sa.Column('id', sa.Integer(), primary_key=True),
        _ref('request_id', 'sales_requests', 'CASCADE'),
        _ref('order_id', 'sales_orders', 'CASCADE'),
        sa.Column('scan', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('key', sa.String(255), nullable=False),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('ctype', sa.String(100), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False),
        _ref('by_id', 'users'),
        sa.Column('at', TS, nullable=False),
    )
    op.create_table(
        'sales_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        _ref('request_id', 'sales_requests', 'CASCADE'),
        _ref('order_id', 'sales_orders', 'CASCADE'),
        sa.Column('action', sa.String(24), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        _ref('user_id', 'users'),
        sa.Column('at', TS, nullable=False),
    )
    for table in ('sales_files', 'sales_events'):
        for col in ('request_id', 'order_id'):
            op.create_index(f'ix_{table}_{col}', table, [col])
    for col in ('action', 'at'):
        op.create_index(f'ix_sales_events_{col}', 'sales_events', [col])
    op.create_table(
        'customer_owners',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('customer', sa.String(200), nullable=False),
        _ref('user_id', 'users', 'CASCADE', nullable=False),
    )
    op.create_index('ix_customer_owners_customer', 'customer_owners', ['customer'], unique=True)
    op.create_index('ix_customer_owners_user_id', 'customer_owners', ['user_id'])
    with op.batch_alter_table('work_tasks') as t:
        t.add_column(sa.Column('rework', sa.Text(), nullable=False, server_default=''))
    with op.batch_alter_table('machines') as t:
        t.add_column(sa.Column('order_id', sa.Integer()))
        t.create_foreign_key('fk_machines_order_id', 'sales_orders', ['order_id'], ['id'], ondelete='SET NULL')
        t.create_index('ix_machines_order_id', ['order_id'])
    conn = op.get_bind()
    for gid, perms in conn.execute(sa.select(GROUPS.c.id, GROUPS.c.permissions)).all():
        if perms and 'sales' not in perms and (lv := level(perms)):
            conn.execute(GROUPS.update().where(GROUPS.c.id == gid).values(permissions={**perms, 'sales': lv}))


def downgrade() -> None:
    conn = op.get_bind()
    for gid, perms in conn.execute(sa.select(GROUPS.c.id, GROUPS.c.permissions)).all():
        if perms and 'sales' in perms:
            conn.execute(GROUPS.update().where(GROUPS.c.id == gid).values(permissions={k: v for k, v in perms.items() if k != 'sales'}))
    with op.batch_alter_table('machines') as t:
        t.drop_index('ix_machines_order_id')
        t.drop_constraint('fk_machines_order_id', type_='foreignkey')
        t.drop_column('order_id')
    with op.batch_alter_table('work_tasks') as t:
        t.drop_column('rework')
    for table in ('customer_owners', 'sales_events', 'sales_files', 'sales_requests', 'sales_order_stages', 'sales_order_lines', 'sales_orders'):
        op.drop_table(table)
