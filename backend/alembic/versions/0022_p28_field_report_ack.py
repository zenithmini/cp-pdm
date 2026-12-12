"""P28：現場回報首次回應時間（統計用）

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-12 16:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None

ACTIONS = ['field_report_acknowledge', 'field_report_reply', 'field_report_resolve', 'field_report_convert']


def upgrade() -> None:
    with op.batch_alter_table('field_reports') as b:
        b.add_column(sa.Column('first_response_at', sa.DateTime(timezone=True), nullable=True))

    # 回填：稽核紀錄裡最早的處理動作；沒有就用結案時間
    bind = op.get_bind()
    fr = sa.table('field_reports', sa.column('id'), sa.column('resolved_at'), sa.column('first_response_at'))
    logs = sa.table('audit_logs', sa.column('action'), sa.column('entity_type'), sa.column('entity_id'), sa.column('created_at'))
    first = dict(
        bind.execute(
            sa.select(logs.c.entity_id, sa.func.min(logs.c.created_at))
            .where(logs.c.entity_type == 'field_report', logs.c.action.in_(ACTIONS))
            .group_by(logs.c.entity_id)
        ).all()
    )
    for rid, resolved_at in bind.execute(sa.select(fr.c.id, fr.c.resolved_at)).all():
        at = first.get(rid) or resolved_at
        if at is not None:
            bind.execute(sa.update(fr).where(fr.c.id == rid).values(first_response_at=at))


def downgrade() -> None:
    with op.batch_alter_table('field_reports') as b:
        b.drop_column('first_response_at')
