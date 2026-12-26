"""second login step; warnings before a key ends"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("totp_secret", sa.String(length=300), nullable=True))
    op.add_column("users", sa.Column("totp_step", sa.Integer(), nullable=True))
    # Logins from before were made with a password only, so everyone signs in again.
    op.execute("DELETE FROM logins")
    op.add_column("logins", sa.Column("verified", sa.Boolean(), nullable=False))
    op.add_column("logins", sa.Column("pending_secret", sa.String(length=300), nullable=True))
    op.add_column("agent_keys", sa.Column("told_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "recovery_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_recovery_codes_user_id"), "recovery_codes", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_recovery_codes_user_id"), table_name="recovery_codes")
    op.drop_table("recovery_codes")
    op.drop_column("agent_keys", "told_at")
    # Back to password only: a login that never passed the second step must not become a full one.
    op.execute("DELETE FROM logins")
    op.drop_column("logins", "pending_secret")
    op.drop_column("logins", "verified")
    op.drop_column("users", "totp_step")
    op.drop_column("users", "totp_secret")
