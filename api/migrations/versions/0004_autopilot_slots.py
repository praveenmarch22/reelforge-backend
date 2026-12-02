"""Autopilot: several Reels a day and a sport mix (docs/AUTOPILOT.md, revised 2026-12-02).

`run_hour_utc` becomes `run_hours_utc` (1 to 4 hours), the weekday `rotation` becomes `mix`
(shares that add up to 100), and `last_run_on` becomes `last_slot_at`.

Revision ID: 0004
Revises: 0003
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SPORTS = ("football", "f1", "cricket")
DEFAULT_MIX = {"football": 75, "cricket": 15, "f1": 10}
# What every row was given on first use. A row that still has it never chose a week, so it gets
# the new default and not 57/29/14 (QAS-001).
OLD_DEFAULT_ROTATION = {
    "0": "football", "1": "f1", "2": "football", "3": "cricket", "4": "football", "5": "f1", "6": "football",
}  # fmt: skip


def mix_from_rotation(rotation) -> dict:
    """The share of the week each sport had, in whole numbers that add up to 100."""
    days = [s for s in (rotation or {}).values() if s in SPORTS]
    if not days or rotation == OLD_DEFAULT_ROTATION:
        return dict(DEFAULT_MIX)
    exact = {s: days.count(s) * 100 / len(days) for s in SPORTS}
    mix = {s: int(exact[s]) for s in SPORTS}
    # The points lost to rounding go to the largest remainders.
    for s in sorted(SPORTS, key=lambda s: exact[s] - mix[s], reverse=True)[: 100 - sum(mix.values())]:
        mix[s] += 1
    return mix


def upgrade():
    op.execute(
        """
ALTER TABLE autopilot_settings
  ADD COLUMN run_hours_utc smallint[] NOT NULL DEFAULT '{17}',
  ADD COLUMN mix jsonb NOT NULL DEFAULT '{"football": 75, "cricket": 15, "f1": 10}'::jsonb,
  ADD COLUMN auto_refill boolean NOT NULL DEFAULT true,
  ADD COLUMN last_slot_at timestamptz;
UPDATE autopilot_settings SET
  run_hours_utc = ARRAY[run_hour_utc],
  last_slot_at = (last_run_on + make_interval(hours => run_hour_utc)) AT TIME ZONE 'UTC';
ALTER TABLE autopilot_settings ADD CONSTRAINT autopilot_settings_run_hours_check CHECK (
  cardinality(run_hours_utc) BETWEEN 1 AND 4
  AND run_hours_utc <@ ARRAY[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23]::smallint[]
);
"""
    )
    bind = op.get_bind()
    for user_id, rotation in bind.execute(sa.text("SELECT user_id, rotation FROM autopilot_settings")).all():
        bind.execute(
            sa.text("UPDATE autopilot_settings SET mix = CAST(:mix AS jsonb) WHERE user_id = :user_id"),
            {"mix": json.dumps(mix_from_rotation(rotation)), "user_id": user_id},
        )
    op.execute(
        """
ALTER TABLE autopilot_settings
  DROP COLUMN run_hour_utc,
  DROP COLUMN rotation,
  DROP COLUMN last_run_on;
"""
    )


def downgrade():
    # The weekday rotation can't be rebuilt from shares: every row gets the original default.
    op.execute(
        """
ALTER TABLE autopilot_settings
  ADD COLUMN run_hour_utc smallint NOT NULL DEFAULT 17 CHECK (run_hour_utc BETWEEN 0 AND 23),
  ADD COLUMN rotation jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN last_run_on date;
UPDATE autopilot_settings SET
  run_hour_utc = run_hours_utc[array_upper(run_hours_utc, 1)],
  rotation = '{"0": "football", "1": "f1", "2": "football", "3": "cricket", "4": "football",
               "5": "f1", "6": "football"}'::jsonb,
  last_run_on = (last_slot_at AT TIME ZONE 'UTC')::date;
ALTER TABLE autopilot_settings
  DROP CONSTRAINT autopilot_settings_run_hours_check,
  DROP COLUMN run_hours_utc,
  DROP COLUMN mix,
  DROP COLUMN auto_refill,
  DROP COLUMN last_slot_at;
"""
    )
