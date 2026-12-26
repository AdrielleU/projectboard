"""which key wrote a comment"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("comments", sa.Column("via", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("comments", "via")
