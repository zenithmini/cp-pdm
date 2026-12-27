"""P110 LINE 通知與查詢：綁定、綁定碼、已處理事件、待發訊息。

Revision ID: 0090
Revises: 0089
"""

import sqlalchemy as sa

from alembic import op

revision = '0090'
down_revision = '0089'
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def _user() -> sa.Column:
    return sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)


def _index(table: str, *cols: str, unique: bool = False) -> None:
    for c in cols:
        op.create_index(f'ix_{table}_{c}', table, [c], unique=unique)


def upgrade() -> None:
    op.create_table(
        'line_accounts',
        sa.Column('id', sa.Integer(), primary_key=True),
        _user(),
        sa.Column('line_user_id', sa.String(64), nullable=False),
        sa.Column('muted', sa.JSON(), nullable=False),
        sa.Column('digest_on', sa.Date()),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('seen_at', TS),
    )
    _index('line_accounts', 'user_id', 'line_user_id', unique=True)
    op.create_table(
        'line_codes',
        sa.Column('id', sa.Integer(), primary_key=True),
        _user(),
        sa.Column('code_hash', sa.String(64), nullable=False),
        sa.Column('expires_at', TS, nullable=False),
    )
    _index('line_codes', 'user_id', 'code_hash', unique=True)
    op.create_table(
        'line_events',
        sa.Column('id', sa.String(64), primary_key=True),
        sa.Column('line_user_id', sa.String(64), nullable=False),
        sa.Column('bad', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('at', TS, nullable=False),
    )
    _index('line_events', 'line_user_id', 'at')
    op.create_table(
        'line_pushes',
        sa.Column('id', sa.Integer(), primary_key=True),
        _user(),
        sa.Column('line_user_id', sa.String(64), nullable=False),
        sa.Column('kind', sa.String(8), nullable=False),
        sa.Column('items', sa.Integer(), nullable=False),
        sa.Column('payload', sa.JSON()),
        sa.Column('retry_key', sa.String(36), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('next_at', TS, nullable=False),
        sa.Column('error', sa.String(300), nullable=False),
        sa.Column('created_at', TS, nullable=False),
        sa.Column('sent_at', TS),
    )
    _index('line_pushes', 'user_id', 'status', 'created_at')
    op.create_table(
        'line_notices',
        sa.Column('id', sa.Integer(), primary_key=True),
        _user(),
        sa.Column('key', sa.String(80), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('card', sa.JSON(), nullable=False),
        sa.Column('urgent', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('hold', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('push_id', sa.Integer(), sa.ForeignKey('line_pushes.id', ondelete='SET NULL')),
        sa.Column('ready_at', TS, nullable=False),
        sa.Column('created_at', TS, nullable=False),
        sa.UniqueConstraint('user_id', 'key', name='uq_line_notice'),
    )
    _index('line_notices', 'user_id', 'status', 'push_id', 'created_at')


def downgrade() -> None:
    for t in ('line_notices', 'line_pushes', 'line_events', 'line_codes', 'line_accounts'):
        op.drop_table(t)
