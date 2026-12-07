"""Autopilot identity (docs/AUTOPILOT_IDENTITY.md, I-1): the channel's narrator, described by the
creator and given to every autopilot script.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE autopilot_settings ADD COLUMN narrator text NOT NULL DEFAULT ''")


def downgrade():
    op.execute("ALTER TABLE autopilot_settings DROP COLUMN narrator")
