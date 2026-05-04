# app/core/limits.py
import threading
# tune these later
HEAVY_QUERY_LIMIT = 2
LIGHT_QUERY_LIMIT = 20

heavy_semaphore = threading.Semaphore(HEAVY_QUERY_LIMIT)
light_semaphore = threading.Semaphore(LIGHT_QUERY_LIMIT)
