from celery import Celery

from flexvpn.settings import Settings

settings = Settings()
app = Celery("flexvpn", broker=settings.redis_url.get_secret_value())
app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
)
# Outbox claim/ack primitives live in outbox.py. Business dispatch remains Phase 3.
