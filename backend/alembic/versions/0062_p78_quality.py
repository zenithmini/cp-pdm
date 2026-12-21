"""P78 品質異常與 8D 改善：品質異常單、損失成本、行動項目、附件、時間軸。

Revision ID: 0062
Revises: 0061
"""

import sqlalchemy as sa

from alembic import op

revision = '0062'
down_revision = '0061'
branch_labels = None
depends_on = None


def _user(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        'quality_issues',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, unique=True, index=True),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('severity', sa.String(16), nullable=False, server_default='major', index=True),
        sa.Column('category', sa.String(16), nullable=False, server_default='other', index=True),
        sa.Column('status', sa.String(24), nullable=False, server_default='open', index=True),
        sa.Column('source_type', sa.String(24), nullable=False, server_default='manual', index=True),
        sa.Column('source_id', sa.Integer(), nullable=True, index=True),
        sa.Column('source_label', sa.String(255), nullable=False, server_default=''),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('part_id', sa.Integer(), sa.ForeignKey('purchased_parts.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('vendor_id', sa.Integer(), sa.ForeignKey('vendors.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('lot_no', sa.String(64), nullable=False, server_default=''),
        sa.Column('qty_affected', sa.Float(), nullable=True),
        sa.Column('responsibility', sa.String(16), nullable=False, server_default='unknown', index=True),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('team_ids', sa.JSON(), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=True, index=True),
        sa.Column('overdue_notified_on', sa.Date(), nullable=True),
        *[sa.Column(c, sa.Text(), nullable=False, server_default='') for c in
          ('description', 'containment', 'root_cause')],
        sa.Column('why_analysis', sa.JSON(), nullable=False),
        *[sa.Column(c, sa.Text(), nullable=False, server_default='') for c in
          ('escape_point', 'corrective', 'implemented_note')],
        sa.Column('implemented_on', sa.Date(), nullable=True),
        *[sa.Column(c, sa.Text(), nullable=False, server_default='') for c in ('preventive', 'closing_note')],
        _user('submitted_by_id'),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        _user('closed_by_id'),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True, index=True),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('ecr_id', sa.Integer(), sa.ForeignKey('change_requests.id', ondelete='SET NULL'), nullable=True),
        sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('lessons.id', ondelete='SET NULL'), nullable=True),
        sa.Column('fmea_row_id', sa.Integer(), sa.ForeignKey('fmea_rows.id', ondelete='SET NULL'), nullable=True),
        sa.Column('portal_token', sa.String(64), nullable=True, unique=True, index=True),
        sa.Column('portal_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('vendor_status', sa.String(16), nullable=False, server_default='none', index=True),
        sa.Column('vendor_requested_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('vendor_reply', sa.JSON(), nullable=False),
        sa.Column('vendor_reply_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'quality_issue_costs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issue_id', sa.Integer(), sa.ForeignKey('quality_issues.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('kind', sa.String(16), nullable=False, server_default='other'),
        sa.Column('qty', sa.Float(), nullable=True),
        sa.Column('amount', sa.Float(), nullable=False, server_default='0'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('recoverable', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('recovered_amount', sa.Float(), nullable=False, server_default='0'),
        _user('by_id'),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'quality_issue_actions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issue_id', sa.Integer(), sa.ForeignKey('quality_issues.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('stage', sa.String(16), nullable=False, server_default='corrective'),
        sa.Column('text', sa.Text(), nullable=False, server_default=''),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('due_on', sa.Date(), nullable=True, index=True),
        sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
        _user('done_by_id'),
        sa.Column('evidence', sa.Text(), nullable=False, server_default=''),
        sa.Column('overdue_notified_on', sa.Date(), nullable=True),
    )
    op.create_table(
        'quality_issue_files',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issue_id', sa.Integer(), sa.ForeignKey('quality_issues.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('key', sa.String(500), nullable=False),
        sa.Column('name', sa.String(255), nullable=False, server_default=''),
        sa.Column('ctype', sa.String(100), nullable=False, server_default='application/octet-stream'),
        sa.Column('size', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('from_vendor', sa.Boolean(), nullable=False, server_default=sa.false()),
        _user('by_id'),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'quality_issue_logs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issue_id', sa.Integer(), sa.ForeignKey('quality_issues.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('kind', sa.String(16), nullable=False, server_default='comment'),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        _user('by_id'),
        sa.Column('by_name', sa.String(100), nullable=False, server_default=''),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    for t in ('quality_issue_logs', 'quality_issue_files', 'quality_issue_actions', 'quality_issue_costs', 'quality_issues'):
        op.drop_table(t)
