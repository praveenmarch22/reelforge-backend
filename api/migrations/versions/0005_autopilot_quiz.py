"""Quiz autopilot and playlists (docs/AUTOPILOT_QUIZ.md, "Data").

autopilot_settings gets a `kind` (legends | quiz) as part of its key, and a playlist; topics get
a `kind`; jobs get the `quiz` type.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
ALTER TABLE autopilot_settings
  ADD COLUMN kind text NOT NULL DEFAULT 'legends' CHECK (kind IN ('legends', 'quiz')),
  ADD COLUMN playlist_title text NOT NULL DEFAULT '' CHECK (char_length(playlist_title) <= 60),
  ADD COLUMN playlist_id text;
UPDATE autopilot_settings SET playlist_title = 'Sports Legends';
ALTER TABLE autopilot_settings DROP CONSTRAINT autopilot_settings_pkey;
ALTER TABLE autopilot_settings ADD PRIMARY KEY (user_id, kind);

ALTER TABLE autopilot_topics
  ADD COLUMN kind text NOT NULL DEFAULT 'legends' CHECK (kind IN ('legends', 'quiz'));
DROP INDEX autopilot_topics_user_idx;
CREATE INDEX autopilot_topics_user_idx ON autopilot_topics (user_id, kind, status, position);

ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN
  ('ideas','script','rewrite_scene','hooks','caption','voice','transcribe','visual','keyframe','ai_video',
   'music','render','publish','autopilot_topics','quiz'));
"""
    )


def downgrade():
    op.execute(
        """
-- A quiz still being written gives its credit back and leaves its Reel as an empty draft, as a
-- failed job would (test report BUG-001); then the quiz jobs go.
INSERT INTO credit_ledger (user_id, amount, kind, job_id, note)
SELECT user_id, credits_reserved, 'refund', id, 'Refund: Quiz questions'
FROM jobs WHERE type = 'quiz' AND state IN ('queued', 'running') AND credits_reserved > 0
ON CONFLICT DO NOTHING;
UPDATE credit_accounts a SET balance = a.balance + j.total
FROM (
  SELECT user_id, sum(credits_reserved) AS total FROM jobs
  WHERE type = 'quiz' AND state IN ('queued', 'running') AND credits_reserved > 0
  GROUP BY user_id
) j
WHERE a.user_id = j.user_id;
UPDATE projects SET status = 'draft'
WHERE status = 'scripting'
  AND id IN (SELECT project_id FROM jobs WHERE type = 'quiz' AND state IN ('queued', 'running'));
DELETE FROM jobs WHERE type = 'quiz';
ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN
  ('ideas','script','rewrite_scene','hooks','caption','voice','transcribe','visual','keyframe','ai_video',
   'music','render','publish','autopilot_topics'));

DELETE FROM autopilot_topics WHERE kind = 'quiz';
DROP INDEX autopilot_topics_user_idx;
ALTER TABLE autopilot_topics DROP COLUMN kind;
CREATE INDEX autopilot_topics_user_idx ON autopilot_topics (user_id, status, position);

DELETE FROM autopilot_settings WHERE kind = 'quiz';
ALTER TABLE autopilot_settings DROP CONSTRAINT autopilot_settings_pkey;
ALTER TABLE autopilot_settings ADD PRIMARY KEY (user_id);
ALTER TABLE autopilot_settings DROP COLUMN kind, DROP COLUMN playlist_title, DROP COLUMN playlist_id;
"""
    )
