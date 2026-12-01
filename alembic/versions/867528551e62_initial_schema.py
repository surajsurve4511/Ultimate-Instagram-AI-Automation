"""initial_schema

Revision ID: 867528551e62
Revises: 
Create Date: 2026-03-03 12:47:29.092264

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from src.database.models import Base


# revision identifiers, used by Alembic.
revision: str = '867528551e62'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Keep the initial schema aligned with the declarative SQLAlchemy models.
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    """Downgrade schema."""
    Base.metadata.drop_all(bind=op.get_bind())
