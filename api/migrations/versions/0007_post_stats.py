"""Watch numbers of the autopilot Shorts (docs/AUTOPILOT_IDENTITY.md, I-7).

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        CREATE TABLE post_stats (
            post_id uuid PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE,
            views bigint,
            likes bigint,
            comments bigint,
            analytics_views bigint,
            engaged_views bigint,
            average_view_seconds numeric(8, 2),
            average_view_percentage numeric(7, 2),
            shares bigint,
            subscribers_gained bigint,
            analytics_through date,
            refreshed_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade():
    op.execute("DROP TABLE post_stats")
