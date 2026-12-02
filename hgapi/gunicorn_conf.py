"""Gunicorn config for the HiGlass tile server.

Only purpose: make django-prometheus multiprocess mode correct. With multiple
workers, each has its own metric registry; prometheus_client aggregates them from
files in PROMETHEUS_MULTIPROC_DIR (set in entrypoint.sh). When a worker exits, its
file must be marked dead so stale series don't linger.
"""


def child_exit(server, worker):
    from prometheus_client import multiprocess
    multiprocess.mark_process_dead(worker.pid)
    # S3-served .mcool (tilesets/s3_cooler.py): each worker has its own block-cache folder,
    # which nobody reads once the worker is gone. No-op when HG_MCOOL_S3_URL is unset.
    from tilesets.s3_cooler import remove_worker_cache
    remove_worker_cache(worker.pid)
