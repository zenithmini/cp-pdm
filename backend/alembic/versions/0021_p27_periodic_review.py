"""P27：規範與型錄定期複審

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-12 14:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None

DEFAULT_MONTHS = {"standard": 24, "form": 24, "catalog": 12}


def upgrade() -> None:
    with op.batch_alter_table('documents') as b:
        b.add_column(sa.Column('review_owner_id', sa.Integer(), nullable=True))
        b.add_column(sa.Column('review_months', sa.Integer(), nullable=True))
        b.add_column(sa.Column('last_reviewed_at', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('review_due', sa.Date(), nullable=True))
        b.add_column(sa.Column('review_reminded_on', sa.Date(), nullable=True))
        b.create_foreign_key('fk_documents_review_owner_id', 'users', ['review_owner_id'], ['id'])
        b.create_index('ix_documents_review_due', ['review_due'])
    op.create_table(
        'document_periodic_reviews',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=True),
        sa.Column('result', sa.String(length=16), nullable=False),
        sa.Column('comment', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['version_id'], ['document_versions.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_document_periodic_reviews_document_id', 'document_periodic_reviews', ['document_id'])
    op.create_index('ix_document_periodic_reviews_created_at', 'document_periodic_reviews', ['created_at'])

    # 回填：既有已發行的規範、表單、型錄，依預設週期從最新發行日起算
    from app.services.periodic_review import add_months

    bind = op.get_bind()
    docs = sa.table('documents', sa.column('id'), sa.column('doc_type'), sa.column('state'), sa.column('review_due'))
    vers = sa.table('document_versions', sa.column('document_id'), sa.column('released_at'))
    rows = bind.execute(
        sa.select(docs.c.id, docs.c.doc_type, sa.func.max(vers.c.released_at))
        .select_from(docs.join(vers, vers.c.document_id == docs.c.id))
        .where(docs.c.doc_type.in_(list(DEFAULT_MONTHS)), docs.c.state == 'released', vers.c.released_at.is_not(None))
        .group_by(docs.c.id, docs.c.doc_type)
    ).all()
    for doc_id, doc_type, released_at in rows:
        if isinstance(released_at, str):  # SQLite 回傳字串
            from datetime import datetime

            released_at = datetime.fromisoformat(released_at)
        due = add_months(released_at.date(), DEFAULT_MONTHS[str(doc_type)])
        bind.execute(sa.update(docs).where(docs.c.id == doc_id).values(review_due=due))


def downgrade() -> None:
    op.drop_index('ix_document_periodic_reviews_created_at', table_name='document_periodic_reviews')
    op.drop_index('ix_document_periodic_reviews_document_id', table_name='document_periodic_reviews')
    op.drop_table('document_periodic_reviews')
    with op.batch_alter_table('documents') as b:
        b.drop_index('ix_documents_review_due')
        b.drop_constraint('fk_documents_review_owner_id', type_='foreignkey')
        b.drop_column('review_reminded_on')
        b.drop_column('review_due')
        b.drop_column('last_reviewed_at')
        b.drop_column('review_months')
        b.drop_column('review_owner_id')
