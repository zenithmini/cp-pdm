"""P84 多語系：對照詞庫、品名翻譯、機台出貨文件語言、隨機文件語言。

Revision ID: 0067
Revises: 0066
"""

import sqlalchemy as sa

from alembic import op

revision = '0067'
down_revision = '0066'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'glossary_terms',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('zh', sa.String(255), nullable=False, unique=True, index=True),
        sa.Column('en', sa.String(500), nullable=False, server_default=''),
        sa.Column('zh_cn', sa.String(500), nullable=False, server_default=''),
        sa.Column('en_status', sa.String(10), nullable=False, server_default=''),
        sa.Column('cn_status', sa.String(10), nullable=False, server_default=''),
        sa.Column('category', sa.String(10), nullable=False, server_default='term'),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'translations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(10), nullable=False, index=True),
        sa.Column('ref_id', sa.Integer(), nullable=False, index=True),
        sa.Column('lang', sa.String(8), nullable=False),
        sa.Column('text', sa.String(500), nullable=False, server_default=''),
        sa.Column('status', sa.String(10), nullable=False, server_default='suggested'),
        sa.Column('source', sa.String(10), nullable=False, server_default='manual'),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('kind', 'ref_id', 'lang', name='uq_translations_kind_ref_lang'),
    )
    with op.batch_alter_table('machines') as b:
        b.add_column(sa.Column('doc_lang', sa.String(8), nullable=False, server_default='zh-TW'))
        b.add_column(sa.Column('doc_bilingual', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('ship_doc_defs') as b:
        b.add_column(sa.Column('lang', sa.String(8), nullable=False, server_default=''))


def downgrade() -> None:
    with op.batch_alter_table('ship_doc_defs') as b:
        b.drop_column('lang')
    with op.batch_alter_table('machines') as b:
        b.drop_column('doc_bilingual')
        b.drop_column('doc_lang')
    op.drop_table('translations')
    op.drop_table('glossary_terms')
