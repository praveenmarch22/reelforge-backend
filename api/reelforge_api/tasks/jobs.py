from celery import shared_task

from .. import autopilot, cleanup, connections, credits, jobs, stats


@shared_task(
    name="jobs.run",
    acks_late=True,
    ignore_result=True,
    # Language-model jobs (queue llm). Time limits for other queues come with their tasks.
    soft_time_limit=240,
    time_limit=300,
)
def run_job(job_id: str) -> None:
    """Runs one job (jobs.run). A second delivery of the same task finds the job no longer
    queued and does nothing."""
    jobs.run(job_id)


@shared_task(name="jobs.fail_stuck", ignore_result=True)
def fail_stuck_jobs() -> int:
    """Every 5 minutes: jobs past their time limit fail and are refunded (G-11)."""
    return jobs.fail_stuck()


@shared_task(name="autopilot.start", ignore_result=True)
def autopilot_start() -> int:
    """Hourly: low queues are refilled, and a Reel is started for every creator who has a daily
    time that has come (AUTOPILOT.md)."""
    return autopilot.start_due()


@shared_task(name="autopilot.advance", ignore_result=True)
def autopilot_advance() -> int:
    """Every 2 minutes: each autopilot run under way moves one step."""
    return autopilot.advance_all()


@shared_task(name="files.clean_replaced", ignore_result=True)
def clean_replaced_files() -> int:
    """Daily: files replaced more than 7 days ago that nothing uses are deleted (B8, F-2)."""
    return cleanup.clean_replaced()


@shared_task(name="autopilot.stats", ignore_result=True)
def autopilot_stats() -> int:
    """Every 6 hours: the watch numbers of the autopilot Shorts of the last 28 days (I-7)."""
    return stats.refresh_all()


@shared_task(name="connections.check", ignore_result=True)
def check_connections() -> int:
    """Daily: YouTube connections whose token was revoked or expired show "reconnect" (B6)."""
    return connections.check_connections()


@shared_task(name="credits.reset_monthly", ignore_result=True)
def reset_monthly_credits() -> int:
    """Hourly: accounts whose reset date has passed get their allowance again (CR-4)."""
    return credits.reset_due_accounts()
