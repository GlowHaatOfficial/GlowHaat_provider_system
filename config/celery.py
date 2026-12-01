"""Celery application.

The beat schedule is empty while the domain apps are cleared. Add entries as
each app's tasks return; django-celery-beat's DatabaseScheduler also lets ops
add schedules without a deploy.
"""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("glowhaat_provider")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {}


@app.task(bind=True, ignore_result=True)
def debug_task(self) -> str:  # pragma: no cover - smoke helper
    return f"celery ok: {self.request.id}"
