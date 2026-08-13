import os

from celery import Celery
from celery.signals import worker_process_init

from state import state

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

celery_app = Celery(
    "chromapi",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["tasks"],
)

celery_app.conf.update(
    task_track_started=True,
    # Must not be shorter than the on-disk retention (config.JOBS_TTL_HOURS, 24h). The
    # download URL is only discoverable through the status endpoint, so with the old
    # 1-hour value a finished export spent 23 of its 24 hours on disk with no way for
    # the caller to find it. One number, both places.
    result_expires=int(os.getenv("CELERY_RESULT_EXPIRES", 86_400)),
    # Bound task runtime. With only CELERY_CONCURRENCY workers (default 2), a single
    # pathological export would otherwise occupy a slot indefinitely and stall the
    # queue for everyone. soft limit raises SoftTimeLimitExceeded so the task can
    # clean up; hard limit kills it.
    task_soft_time_limit=int(os.getenv("CELERY_SOFT_TIME_LIMIT", 1800)),   # 30 min
    task_time_limit=int(os.getenv("CELERY_TIME_LIMIT", 2100)),             # 35 min
    # Don't let one worker hoard queued jobs while another sits idle.
    worker_prefetch_multiplier=1,
    # Re-queue a task if the worker dies mid-run instead of losing it silently.
    task_acks_late=True,
    # Emit task-lifecycle events so celery-exporter can report queue depth, task
    # rate, and durations. Without both flags the exporter connects but sees nothing.
    worker_send_task_events=True,
    task_send_sent_event=True,
    # Retention sweep of JOBS_DIR, hourly. Runs via the worker's embedded beat (-B in
    # the compose command), which is correct only while there is a single worker
    # container — if this is ever scaled out, move beat to its own service or every
    # replica will schedule its own sweep.
    beat_schedule={
        "cleanup-jobs-hourly": {
            "task": "tasks.cleanup_jobs_task",
            "schedule": float(os.getenv("JOBS_CLEANUP_INTERVAL_SECONDS", 3600)),
        },
    },
)

@worker_process_init.connect
def load_state_on_worker_process(**kwargs):
    print("LOADING STATE IN CELERY")
    state.load()
    print(state.M_main)

