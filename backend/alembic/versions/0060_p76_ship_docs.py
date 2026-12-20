"""P76 出貨文件包；P75 指導書與紀錄加種類（組裝／出廠檢驗）。

Revision ID: 0060
Revises: 0059
"""

import sqlalchemy as sa

from alembic import op

revision = '0060'
down_revision = '0059'
branch_labels = None
depends_on = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)


def upgrade() -> None:
    with op.batch_alter_table('work_instructions') as b:
        b.add_column(sa.Column('kind', sa.String(12), nullable=False, server_default='assembly'))
    with op.batch_alter_table('assembly_records') as b:
        b.add_column(sa.Column('kind', sa.String(12), nullable=False, server_default='assembly'))
        b.drop_constraint('uq_assembly_records_machine_doc', type_='unique')
        b.create_unique_constraint('uq_assembly_records_machine_doc_kind', ['machine_id', 'document_id', 'kind'])

    op.create_table(
        'ship_doc_defs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('model_document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('document_id', sa.Integer(), sa.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('label', sa.String(100), nullable=False, server_default=''),
        sa.Column('revision_mode', sa.String(10), nullable=False, server_default='machine'),
        sa.UniqueConstraint('model_document_id', 'document_id', name='uq_ship_doc_defs_model_doc'),
    )
    op.create_index('ix_ship_doc_defs_model_document_id', 'ship_doc_defs', ['model_document_id'])
    op.create_index('ix_ship_doc_defs_document_id', 'ship_doc_defs', ['document_id'])

    op.create_table(
        'ship_packages',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('machine_id', sa.Integer(), sa.ForeignKey('machines.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='draft'),
        sa.Column('cert_note', sa.Text(), nullable=False, server_default=''),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        _user('approved_by_id'),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('pdf_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('zip_key', sa.String(255), nullable=False, server_default=''),
        sa.Column('pdf_pages', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cancel_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('token', sa.String(32), nullable=True),
        sa.Column('token_expires_on', sa.Date(), nullable=True),
        _user('created_by_id'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_ship_packages_number', 'ship_packages', ['number'], unique=True)
    op.create_index('ix_ship_packages_machine_id', 'ship_packages', ['machine_id'])
    op.create_index('ix_ship_packages_status', 'ship_packages', ['status'])
    op.create_index('ix_ship_packages_token', 'ship_packages', ['token'], unique=True)

    op.create_table(
        'ship_package_downloads',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('package_id', sa.Integer(), sa.ForeignKey('ship_packages.id', ondelete='CASCADE'), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('kind', sa.String(8), nullable=False, server_default='pdf'),
        sa.Column('ip', sa.String(64), nullable=False, server_default=''),
    )
    op.create_index('ix_ship_package_downloads_package_id', 'ship_package_downloads', ['package_id'])


def downgrade() -> None:
    op.drop_table('ship_package_downloads')
    op.drop_table('ship_packages')
    op.drop_table('ship_doc_defs')
    # 出廠檢驗紀錄與指導書沒有舊欄位可放，降版時刪除
    op.execute("DELETE FROM assembly_records WHERE kind <> 'assembly'")
    op.execute("DELETE FROM work_instructions WHERE kind <> 'assembly'")
    with op.batch_alter_table('assembly_records') as b:
        b.drop_constraint('uq_assembly_records_machine_doc_kind', type_='unique')
        b.create_unique_constraint('uq_assembly_records_machine_doc', ['machine_id', 'document_id'])
        b.drop_column('kind')
    with op.batch_alter_table('work_instructions') as b:
        b.drop_column('kind')
