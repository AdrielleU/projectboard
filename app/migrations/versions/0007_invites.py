"""invite links; two organizations may have the same name"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(op.f("ix_invites_org_id"), "invites", ["org_id"])
    # Someone could find out that another organization exists, only because its name is taken.
    op.drop_constraint("orgs_name_key", "orgs", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint("orgs_name_key", "orgs", ["name"])
    op.drop_index(op.f("ix_invites_org_id"), table_name="invites")
    op.drop_table("invites")
