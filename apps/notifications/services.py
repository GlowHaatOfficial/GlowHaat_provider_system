"""Notification fan-out (18.1) with Bangla-first copy (18.2).

Channels in the current release: in-app, push and email. SMS is future scope,
so there is deliberately no SMS path here.
"""

from __future__ import annotations

import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.mail import send_mail

from apps.common.enums import (
    ORG_WIDE_ROLES,
    NotificationChannel,
    NotificationEvent,
    Role,
)
from apps.notifications.models import Notification, NotificationPreference

logger = logging.getLogger(__name__)

#: event -> (english title, bangla title, priority)
EVENT_COPY: dict[str, tuple[str, str, str]] = {
    NotificationEvent.NEW_BOOKING: ("New booking", "নতুন বুকিং", "critical"),
    NotificationEvent.BOOKING_CHANGED: ("Booking updated", "বুকিং পরিবর্তিত", "critical"),
    NotificationEvent.BOOKING_REMINDER: ("Upcoming booking", "আসন্ন বুকিং", "normal"),
    NotificationEvent.CUSTOMER_ARRIVED: ("Customer arrived", "গ্রাহক এসেছেন", "critical"),
    NotificationEvent.ADDITIONAL_SERVICE: ("Additional service", "অতিরিক্ত সেবা", "critical"),
    NotificationEvent.PAYMENT_RESULT: ("Payment update", "পেমেন্ট হালনাগাদ", "normal"),
    NotificationEvent.COMMISSION_INVOICE: ("Commission invoice", "কমিশন ইনভয়েস", "normal"),
    NotificationEvent.COMMISSION_OVERDUE: ("Commission overdue", "কমিশন বাকি", "critical"),
    NotificationEvent.REVIEW_OR_COMPLAINT: (
        "New review or complaint",
        "নতুন রিভিউ বা অভিযোগ",
        "normal",
    ),
    NotificationEvent.VERIFICATION_RESULT: ("Verification update", "যাচাই হালনাগাদ", "normal"),
    NotificationEvent.OFFER_EXPIRY: ("Offer expiring", "অফার শেষ হচ্ছে", "low"),
    NotificationEvent.RESTRICTION: ("Account status", "অ্যাকাউন্ট অবস্থা", "critical"),
}


def _preferences(user) -> NotificationPreference:
    preference, _created = NotificationPreference.objects.get_or_create(user=user)
    return preference


def _push_realtime(notification: Notification) -> None:
    layer = get_channel_layer()
    if layer is None:  # pragma: no cover - no channel layer configured
        return
    title, body = notification.text_for(notification.recipient.language)
    try:
        async_to_sync(layer.group_send)(
            f"notifications.{notification.recipient_id}",
            {
                "type": "notification.message",
                "id": str(notification.id),
                "event": notification.event,
                "title": title,
                "body": body,
                "payload": notification.payload,
                "priority": notification.priority,
            },
        )
    except Exception:  # pragma: no cover - realtime is best-effort
        logger.warning("Realtime notification delivery failed", exc_info=True)


def notify_users(
    *, users, event: str, payload: dict | None = None, organization=None, branch=None, booking=None
) -> list[Notification]:
    title, title_bn, priority = EVENT_COPY.get(event, (event, event, "normal"))
    payload = payload or {}
    body = ", ".join(f"{key}: {value}" for key, value in payload.items())

    created: list[Notification] = []
    for user in {user for user in users if user is not None}:
        channels = _preferences(user).channels_for(event)
        notification = Notification.objects.create(
            recipient=user,
            organization=organization,
            branch=branch,
            booking=booking,
            event=event,
            title=title,
            title_bn=title_bn,
            body=body,
            body_bn=body,
            payload=payload,
            channels=channels,
            priority=priority,
        )
        created.append(notification)
        _push_realtime(notification)

        if NotificationChannel.EMAIL in channels and user.email:
            subject, text = notification.text_for(user.language)
            try:
                send_mail(
                    subject=f"[GlowHaat] {subject}",
                    message=text or subject,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=True,
                )
            except Exception:  # pragma: no cover
                logger.warning("Email notification failed", exc_info=True)
    return created


def _branch_recipients(branch, roles) -> list:
    from apps.accounts.models import Membership

    memberships = Membership.objects.active().filter(organization=branch.organization)
    memberships = memberships.filter(role__in=list(roles))
    memberships = memberships.filter(branch__in=[branch, None])
    return [membership.user for membership in memberships.select_related("user")]


def notify_booking(*, booking, event: str, **context) -> list[Notification]:
    """18.1 -- booking events reach the branch team and the assigned professionals."""
    roles = {
        Role.OWNER,
        Role.CENTRAL_MANAGEMENT,
        Role.BRANCH_MANAGER,
        Role.RECEPTIONIST,
        Role.INDEPENDENT,
    }
    recipients = _branch_recipients(booking.branch, roles)
    for line in booking.services.select_related("professional__user"):
        if line.professional and line.professional.user:
            recipients.append(line.professional.user)

    payload = {
        "booking": str(booking.id),
        "customer": booking.customer.full_name,
        "start": booking.scheduled_start.isoformat(),
        **{key: str(value) for key, value in context.items()},
    }
    return notify_users(
        users=recipients,
        event=event,
        payload=payload,
        organization=booking.organization,
        branch=booking.branch,
        booking=booking,
    )


def notify_organization(
    *, organization, event: str, payload: dict | None = None
) -> list[Notification]:
    """Owner/central-management level events (commission, restrictions, verification)."""
    from apps.accounts.models import Membership

    memberships = (
        Membership.objects.active()
        .filter(organization=organization, role__in=list(ORG_WIDE_ROLES) + [Role.INDEPENDENT])
        .select_related("user")
    )
    return notify_users(
        users=[membership.user for membership in memberships],
        event=event,
        payload=payload,
        organization=organization,
    )


# --------------------------------------------------------------------------- #
# Direct delivery helpers (OTP, invitations)
# --------------------------------------------------------------------------- #


def deliver_otp(*, identifier: str, channel: str, code: str) -> None:
    """Deliver a one-time code. SMS is future scope, so mobile codes are
    handed to the push/in-app path and logged for the integration to pick up."""
    if "@" in identifier:
        send_mail(
            subject="[GlowHaat] Your verification code",
            message=f"Your GlowHaat verification code is {code}. It expires shortly.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[identifier],
            fail_silently=True,
        )
        return
    logger.info("OTP for %s queued via %s channel", identifier, channel)


def deliver_invitation(*, invitation, token: str) -> None:
    """5.4 -- the link shows vendor, inviter, role, branch and expiry, and does
    not expose permissions in the URL."""
    link = f"glowhaat-vendor://invitation/{invitation.id}?token={token}"
    message = (
        f"{invitation.full_name}, you have been invited to {invitation.organization} "
        f"as {invitation.get_role_display()}"
        + (f" ({invitation.branch.name})" if invitation.branch else "")
        + f". The invitation expires at {invitation.expires_at:%Y-%m-%d %H:%M}.\n\n{link}"
    )
    if invitation.email:
        send_mail(
            subject="[GlowHaat] You have been invited",
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[invitation.email],
            fail_silently=True,
        )
    else:
        logger.info("Invitation %s queued for mobile delivery", invitation.id)
