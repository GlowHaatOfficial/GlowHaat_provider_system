"""Celery application and the recurring jobs the product plan requires."""

from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("glowhaat_provider")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# Defaults; django_celery_beat (DatabaseScheduler) lets GlowHaat ops edit these
# without a deploy once the rows exist.
app.conf.beat_schedule = {
    # 12.5 / FIN-02: end-of-day commission invoice + in-app and email notice.
    "commission-end-of-day-invoices": {
        "task": "apps.payments.tasks.issue_end_of_day_commission_invoices",
        "schedule": crontab(hour=23, minute=30),
    },
    # 12.5 / FIN-04, FIN-05: 72h warning, day-7 late fee, day-14 restriction.
    "commission-ageing": {
        "task": "apps.payments.tasks.age_commission_invoices",
        "schedule": crontab(hour="*/1", minute=5),
    },
    # 14 / A.2: rolling 90-day vendor reliability recalculation.
    "recalculate-vendor-reliability": {
        "task": "apps.reliability.tasks.recalculate_all_vendor_scores",
        "schedule": crontab(hour=2, minute=0),
    },
    # 18.1: upcoming-booking reminders at 24h and 2h.
    "booking-reminders": {
        "task": "apps.notifications.tasks.send_due_booking_reminders",
        "schedule": crontab(minute="*/15"),
    },
    # 18.1: offer expiry notice 24h before.
    "offer-expiry-notices": {
        "task": "apps.notifications.tasks.send_offer_expiry_notices",
        "schedule": crontab(hour=9, minute=0),
    },
    # 6 / ONB-05, ONB-06: verification document expiry and renewal deadlines.
    "verification-document-expiry": {
        "task": "apps.organizations.tasks.check_verification_document_expiry",
        "schedule": crontab(hour=3, minute=0),
    },
}


@app.task(bind=True, ignore_result=True)
def debug_task(self) -> str:  # pragma: no cover - smoke helper
    return f"celery ok: {self.request.id}"
