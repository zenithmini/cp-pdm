"""P51：試作樣機問題追蹤

Revision ID: 0044
Revises: 0043
Create Date: 2027-02-17 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0044'
down_revision = '0043'
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        'prototype_builds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(40), nullable=False),
        sa.Column('name', sa.String(200), nullable=False, server_default=''),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('top_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='SET NULL'), nullable=True),
        sa.Column('seq', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('status', sa.String(16), nullable=False, server_default='planning'),
        sa.Column('start_date', sa.Date(), nullable=True),
        sa.Column('finish_date', sa.Date(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('bom_snapshot', sa.JSON(), nullable=True),
        sa.Column('bom_label', sa.String(64), nullable=False, server_default=''),
        sa.Column('bom_frozen_at', TZ, nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    for c, u in (('code', True), ('project_id', False), ('top_document_id', False), ('machine_id', False), ('status', False)):
        op.create_index(f'ix_prototype_builds_{c}', 'prototype_builds', [c], unique=u)
    op.create_table(
        'prototype_issues',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=True),
        sa.Column('build_id', sa.Integer(), sa.ForeignKey('prototype_builds.id', ondelete='CASCADE'), nullable=False),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('description', sa.Text(), nullable=False, server_default=''),
        sa.Column('category', sa.String(16), nullable=False, server_default='other'),
        sa.Column('severity', sa.String(1), nullable=False, server_default='B'),
        sa.Column('bom_path', sa.String(100), nullable=False, server_default=''),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
        sa.Column('document_version_label', sa.String(32), nullable=False, server_default=''),
        sa.Column('assignee_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('root_cause', sa.Text(), nullable=False, server_default=''),
        sa.Column('countermeasure', sa.Text(), nullable=False, server_default=''),
        sa.Column('countermeasure_type', sa.String(16), nullable=False, server_default=''),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),
        sa.Column('reject_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('ecr_id', sa.Integer(), sa.ForeignKey('change_requests.id', ondelete='SET NULL'), nullable=True),
        sa.Column('verify_build_id', sa.Integer(), sa.ForeignKey('prototype_builds.id', ondelete='SET NULL'), nullable=True),
        sa.Column('verify_result', sa.String(4), nullable=False, server_default=''),
        sa.Column('verify_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('verified_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('verified_at', TZ, nullable=True),
        sa.Column('closed_at', TZ, nullable=True),
        sa.Column('reminded_on', sa.Date(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', TZ, nullable=False),
        sa.Column('updated_at', TZ, nullable=False),
    )
    for c, u in (('number', True), ('build_id', False), ('category', False), ('severity', False), ('document_id', False),
                 ('assignee_id', False), ('status', False), ('ecr_id', False), ('verify_build_id', False), ('created_at', False)):
        op.create_index(f'ix_prototype_issues_{c}', 'prototype_issues', [c], unique=u)
    op.create_table(
        'prototype_issue_photos',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issue_id', sa.Integer(), sa.ForeignKey('prototype_issues.id', ondelete='CASCADE'), nullable=False),
        sa.Column('storage_key', sa.String(255), nullable=False),
        sa.Column('content_type', sa.String(64), nullable=False, server_default='image/jpeg'),
        sa.Column('width', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('height', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('size', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('uploaded_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', TZ, nullable=False),
    )
    op.create_index('ix_prototype_issue_photos_issue_id', 'prototype_issue_photos', ['issue_id'])
    op.create_table(
        'prototype_issue_comments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('issue_id', sa.Integer(), sa.ForeignKey('prototype_issues.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False, server_default='comment'),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', TZ, nullable=False),
    )
    op.create_index('ix_prototype_issue_comments_issue_id', 'prototype_issue_comments', ['issue_id'])


def downgrade() -> None:
    op.drop_index('ix_prototype_issue_comments_issue_id', 'prototype_issue_comments')
    op.drop_table('prototype_issue_comments')
    op.drop_index('ix_prototype_issue_photos_issue_id', 'prototype_issue_photos')
    op.drop_table('prototype_issue_photos')
    for c in ('number', 'build_id', 'category', 'severity', 'document_id', 'assignee_id', 'status', 'ecr_id', 'verify_build_id', 'created_at'):
        op.drop_index(f'ix_prototype_issues_{c}', 'prototype_issues')
    op.drop_table('prototype_issues')
    for c in ('code', 'project_id', 'top_document_id', 'machine_id', 'status'):
        op.drop_index(f'ix_prototype_builds_{c}', 'prototype_builds')
    op.drop_table('prototype_builds')
