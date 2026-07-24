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
    result_expires=3600,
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
)

@worker_process_init.connect
def load_state_on_worker_process(**kwargs):
    print("LOADING STATE IN CELERY")
    state.load()
    print(state.M_main)

