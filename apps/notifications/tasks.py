"""Scheduled notification jobs (18.1)."""

from __future__ import annotations

from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.bookings.models import Booking
from apps.catalog.models import Offer
from apps.common.enums import OPEN_BOOKING_STATUSES, NotificationEvent
from apps.common.models import PlatformConfig
from apps.notifications import services
from apps.notifications.models import Notification


@shared_task
def send_due_booking_reminders() -> dict[str, int]:
    """Reminders at 24 hours and 2 hours before the booking."""
    config = PlatformConfig.load()
    sent = 0
    now = timezone.now()
    for hours in config.booking_reminder_hours or [24, 2]:
        target = now + timedelta(hours=hours)
        window = (target - timedelta(minutes=8), target + timedelta(minutes=8))
        bookings = Booking.objects.filter(
            status__in=list(OPEN_BOOKING_STATUSES),
            scheduled_start__range=window,
        ).select_related("branch", "customer", "organization")
        for booking in bookings:
            already = Notification.objects.filter(
                booking=booking,
                event=NotificationEvent.BOOKING_REMINDER,
                payload__hours_before=str(hours),
            ).exists()
            if already:
                continue
            services.notify_booking(
                booking=booking, event=NotificationEvent.BOOKING_REMINDER, hours_before=hours
            )
            sent += 1
    return {"reminders": sent}


@shared_task
def send_offer_expiry_notices() -> dict[str, int]:
    """Offer expiry notice 24 hours before it ends."""
    now = timezone.now()
    window = (now + timedelta(hours=23), now + timedelta(hours=25))
    offers = Offer.objects.filter(is_active=True, ends_at__range=window).select_related(
        "organization"
    )
    for offer in offers:
        services.notify_organization(
            organization=offer.organization,
            event=NotificationEvent.OFFER_EXPIRY,
            payload={"offer": offer.name, "ends_at": offer.ends_at.isoformat()},
        )
    return {"offers": offers.count()}
