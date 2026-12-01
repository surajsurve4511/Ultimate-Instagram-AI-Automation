"""Allow Instagram Login accounts without a linked Facebook Page.

Revision ID: 1a2b3c4d5e6f
Revises: 867528551e62
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "1a2b3c4d5e6f"
down_revision: Union[str, Sequence[str], None] = "867528551e62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("instagram_accounts") as batch_op:
        batch_op.alter_column("facebook_page_id", existing_type=sa.String(length=100), nullable=True)


def downgrade() -> None:
    with op.batch_alter_table("instagram_accounts") as batch_op:
        batch_op.alter_column("facebook_page_id", existing_type=sa.String(length=100), nullable=False)
