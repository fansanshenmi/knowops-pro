import os

from celery import Celery

celery_app = Celery(
    "knowops",
    broker=os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0"),
    include=["app.tasks.knowledge", "app.tasks.diagnostics", "app.tasks.operations"],
)
celery_app.conf.update(
    task_default_queue=os.environ.get("KNOWLEDGE_QUEUE", "knowledge"),
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=270,
    task_time_limit=300,
    broker_connection_timeout=2,
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "visibility_timeout": 360,
        "socket_timeout": 2,
        "socket_connect_timeout": 2,
    },
    task_routes={
        "diagnostics.process": {"queue": os.environ.get("DIAGNOSTIC_QUEUE", "diagnostics")}
    },
    beat_schedule={
        "operation-resume": {"task": "operations.resume", "schedule": 5.0},
        "knowledge-compensation": {"task": "knowledge.dispatch", "schedule": 5.0},
        "diagnostic-compensation": {"task": "diagnostics.dispatch", "schedule": 5.0},
    },
)
