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
)

@worker_process_init.connect
def load_state_on_worker_process(**kwargs):
    print("LOADING STATE IN CELERY")
    state.load()
    print(state.M_main)

