"""P30：廠商送審（送審項目、每次送審、檔案、內部意見、會簽同仁）

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-12 23:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'submittals',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(32), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('recipient_id', sa.Integer(), sa.ForeignKey('recipients.id'), nullable=True),
        sa.Column('vendor_name', sa.String(200), nullable=False, server_default=''),
        sa.Column('vendor_contact', sa.String(100), nullable=False, server_default=''),
        sa.Column('title', sa.String(255), nullable=False, server_default=''),
        sa.Column('spec_ref', sa.String(255), nullable=False, server_default=''),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('reviewer_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('review_days', sa.Integer(), nullable=False, server_default='7'),
        sa.Column('status', sa.String(16), nullable=False, server_default='waiting'),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('portal_token', sa.String(32), nullable=True, unique=True),
        sa.Column('portal_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('portal_sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('portal_opened_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    )
    for col in ('number', 'project_id', 'recipient_id', 'reviewer_id', 'status'):
        op.create_index(f'ix_submittals_{col}', 'submittals', [col])
    op.create_table(
        'submittal_reviewers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('submittal_id', sa.Integer(), sa.ForeignKey('submittals.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.UniqueConstraint('submittal_id', 'user_id'),
    )
    op.create_index('ix_submittal_reviewers_submittal_id', 'submittal_reviewers', ['submittal_id'])
    op.create_table(
        'submittal_rounds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('submittal_id', sa.Integer(), sa.ForeignKey('submittals.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('submitter_name', sa.String(100), nullable=False, server_default=''),
        sa.Column('submitter_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('submitter_ip', sa.String(64), nullable=False, server_default=''),
        sa.Column('review_due', sa.Date(), nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('code', sa.String(4), nullable=False, server_default=''),
        sa.Column('comment', sa.Text(), nullable=False, server_default=''),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('result_file_id', sa.Integer(), sa.ForeignKey('file_objects.id'), nullable=True),
        sa.Column('result_filename', sa.String(255), nullable=False, server_default=''),
        sa.UniqueConstraint('submittal_id', 'seq'),
    )
    op.create_index('ix_submittal_rounds_submittal_id', 'submittal_rounds', ['submittal_id'])
    op.create_table(
        'submittal_files',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('round_id', sa.Integer(), sa.ForeignKey('submittal_rounds.id', ondelete='CASCADE'), nullable=False),
        sa.Column('file_id', sa.Integer(), sa.ForeignKey('file_objects.id'), nullable=False),
        sa.Column('filename', sa.String(255), nullable=False, server_default=''),
        sa.Column('size', sa.BigInteger(), nullable=False, server_default='0'),
    )
    op.create_index('ix_submittal_files_round_id', 'submittal_files', ['round_id'])
    op.create_table(
        'submittal_comments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('round_id', sa.Integer(), sa.ForeignKey('submittal_rounds.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_submittal_comments_round_id', 'submittal_comments', ['round_id'])


def downgrade() -> None:
    op.drop_table('submittal_comments')
    op.drop_table('submittal_files')
    op.drop_table('submittal_rounds')
    op.drop_table('submittal_reviewers')
    op.drop_table('submittals')
