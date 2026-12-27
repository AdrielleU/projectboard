"""the status page shows the Claude sessions of whoever turned it on

Pages turned on in 0.6.0 go off: they do not say whose sessions to show.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("status_sources")
    op.execute("UPDATE orgs SET status_address = NULL")
    op.add_column("orgs", sa.Column("status_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "orgs_status_by_id_fkey", "orgs", "users", ["status_by_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("orgs_status_by_id_fkey", "orgs", type_="foreignkey")
    op.drop_column("orgs", "status_by_id")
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
