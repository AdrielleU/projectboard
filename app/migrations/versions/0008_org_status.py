"""a status page per organization"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orgs", sa.Column("status_address", sa.String(length=50), nullable=True))
    op.create_unique_constraint("orgs_status_address_key", "orgs", ["status_address"])
    op.create_table(
        "status_sources",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "user_id"], ["org_members.org_id", "org_members.user_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "kind", "name"),
    )
    op.create_index("ix_status_sources_org_id", "status_sources", ["org_id", "user_id"])


def downgrade() -> None:
    op.drop_table("status_sources")
    op.drop_constraint("orgs_status_address_key", "orgs", type_="unique")
    op.drop_column("orgs", "status_address")
