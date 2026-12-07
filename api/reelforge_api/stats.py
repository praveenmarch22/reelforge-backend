"""Watch numbers of the autopilot Shorts (docs/AUTOPILOT_IDENTITY.md, I-7).

Every 6 hours, for each connected YouTube channel: views, likes and comments of each autopilot
Short of the last 28 days (Data API), and, when the channel granted `yt-analytics.readonly`,
engaged views and how much of the Short people watched (Analytics API, 2 to 3 days late).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert

from . import connections
from .extensions import db
from .models import AutopilotTopic, Post, PostStats, YoutubeAccount  # noqa: F401 - PostStats for callers
from .providers.publish import ANALYTICS_SCOPE, PublishError, youtube
from .sessions import now

log = logging.getLogger(__name__)

WINDOW = timedelta(days=28)  # Shorts this young are fetched every 6 hours
FRESH = timedelta(hours=5)  # numbers younger than this aren't fetched again
# Older Shorts are fetched once a week, so no kept number is older than YouTube's 30-day
# storage rule (QAT Q-4).
STALE = timedelta(days=7)
BATCH = 50  # videos per Data API call
# YouTube Analytics counts days in Pacific Time (QAT-001).
PACIFIC = ZoneInfo("America/Los_Angeles")


def pacific_day(at: datetime) -> date:
    return at.astimezone(PACIFIC).date()


def stats_allowed(account: YoutubeAccount | None) -> bool:
    return account is not None and ANALYTICS_SCOPE in (account.scopes or [])


def _whole(value) -> int | None:
    return None if value is None else int(round(float(value)))


def stats_json(row: PostStats | None) -> dict | None:
    if row is None:
        return None
    engaged = None
    if row.engaged_views is not None and row.analytics_views:
        engaged = round(100 * row.engaged_views / row.analytics_views)
    return {
        "views": row.views,
        "likes": row.likes,
        "comments": row.comments,
        "engagedPercent": engaged,
        "watchedPercent": None if row.average_view_percentage is None else round(row.average_view_percentage),
        "watchedSeconds": None if row.average_view_seconds is None else round(row.average_view_seconds),
        "shares": row.shares,
        "subscribersGained": row.subscribers_gained,
        "through": row.analytics_through.isoformat() if row.analytics_through else None,
        "refreshedAt": row.refreshed_at.isoformat().replace("+00:00", "Z"),
    }


def due_posts(account_id, at: datetime) -> list[Post]:
    """The account's autopilot Shorts whose numbers are missing or old: older than 5 hours for
    the Shorts of the last 28 days, older than 7 days for the others."""
    return list(
        db.session.execute(
            select(Post)
            .join(AutopilotTopic, AutopilotTopic.project_id == Post.project_id)
            .outerjoin(PostStats, PostStats.post_id == Post.id)
            .where(
                Post.youtube_account_id == account_id,
                Post.platform == "youtube",
                Post.state == "published",
                Post.media_id.is_not(None),
                or_(
                    PostStats.post_id.is_(None),
                    and_(Post.published_at >= at - WINDOW, PostStats.refreshed_at < at - FRESH),
                    PostStats.refreshed_at < at - STALE,
                ),
            )
            .order_by(Post.published_at)
        ).scalars()
    )


def _save(post_id, values: dict) -> None:
    stmt = insert(PostStats).values(post_id=post_id, **values)
    db.session.execute(stmt.on_conflict_do_update(index_elements=[PostStats.post_id], set_=values))


def refresh_account(account_id, at: datetime | None = None) -> int:
    """Fetches the numbers of one channel's due Shorts. Returns how many were saved."""
    at = at or now()
    posts = due_posts(account_id, at)
    if not posts:
        db.session.commit()
        return 0
    account = db.session.get(YoutubeAccount, account_id)
    analytics = stats_allowed(account)
    try:
        token = connections.access_token(account_id)  # marks the channel "reconnect" if refused
    except PublishError:
        db.session.rollback()
        return 0
    client = youtube(current_app.extensions["settings"])
    today = pacific_day(at).isoformat()
    saved = 0
    for start in range(0, len(posts), BATCH):
        batch = posts[start : start + BATCH]
        try:
            counts = client.video_statistics(token, [p.media_id for p in batch])
        except PublishError as e:
            db.session.rollback()
            if e.code == "reconnect_required":
                connections.mark_reconnect(account_id)  # as uploads do (BUG-001)
            else:
                log.warning("could not fetch video statistics", exc_info=True)
            return saved  # tried again next time
        for post in batch:
            if post.media_id not in counts:
                continue  # deleted on YouTube: the old numbers stay
            c = counts[post.media_id]
            values: dict = {
                "views": c["view"],
                "likes": c["like"],
                "comments": c["comment"],
                "refreshed_at": at,
            }
            if analytics:
                try:
                    found = client.video_analytics(
                        token, post.media_id, pacific_day(post.published_at).isoformat(), today
                    )
                except PublishError as e:
                    if e.code == "reconnect_required":
                        db.session.rollback()
                        connections.mark_reconnect(account_id)
                        return saved
                    if e.code == "no_permission":
                        analytics = False  # granted no more: views, likes and comments only
                        log.warning(
                            "the channel no longer allows watch numbers", extra={"account": str(account_id)}
                        )
                    else:
                        log.warning("could not fetch video analytics", exc_info=True)
                    found = None
                if found is not None:
                    values |= {
                        "analytics_views": _whole(found.get("views")),
                        "engaged_views": _whole(found.get("engagedViews")),
                        "average_view_seconds": found.get("averageViewDuration"),
                        "average_view_percentage": found.get("averageViewPercentage"),
                        "shares": _whole(found.get("shares")),
                        "subscribers_gained": _whole(found.get("subscribersGained")),
                        "analytics_through": pacific_day(at),  # the last day asked for
                    }
            _save(post.id, values)
            db.session.commit()  # each Short on its own, so a later refusal keeps it (BUG-002)
            saved += 1
    return saved


def forget(account_id) -> None:
    """A disconnected channel: its Shorts' numbers are deleted (YouTube's storage rules)."""
    posts = select(Post.id).where(Post.youtube_account_id == account_id)
    db.session.execute(delete(PostStats).where(PostStats.post_id.in_(posts)))


def refresh_all(at: datetime | None = None) -> int:
    """The scheduled task: every connected channel. Returns how many Shorts were updated."""
    ids = list(
        db.session.execute(select(YoutubeAccount.id).where(YoutubeAccount.status == "connected")).scalars()
    )
    db.session.commit()
    total = 0
    for account_id in ids:
        try:
            total += refresh_account(account_id, at)
        except Exception:  # noqa: BLE001 - one channel's trouble doesn't stop the others
            db.session.rollback()
            log.warning("could not refresh watch numbers", exc_info=True)
    return total
