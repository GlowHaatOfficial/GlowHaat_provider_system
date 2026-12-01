"""In-app, push and email notifications (handover doc 18.1).

SMS is deliberately absent: the product plan lists it as future scope.
Each row stores Bangla and English copy so delivery can follow the recipient's
own language preference (18.2).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.common.enums import NotificationChannel, NotificationEvent
from apps.common.models import BaseModel


class Notification(BaseModel):
    class Priority(models.TextChoices):
        CRITICAL = "critical", _("Critical operational alert")
        NORMAL = "normal", _("Normal")
        LOW = "low", _("Low")

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    organization = models.ForeignKey(
        "organizations.VendorOrganization",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
    )
    event = models.CharField(max_length=32, choices=NotificationEvent.choices, db_index=True)
    title = models.CharField(max_length=160)
    title_bn = models.CharField(max_length=160, blank=True)
    body = models.TextField(blank=True)
    body_bn = models.TextField(blank=True)
    payload = models.JSONField(default=dict, blank=True)
    channels = models.JSONField(default=list, blank=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    booking = models.ForeignKey(
        "bookings.Booking",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
    )
    sent_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("notification")
        ordering = ("-sent_at",)
        indexes = [models.Index(fields=["recipient", "read_at", "-sent_at"])]

    def __str__(self) -> str:
        return f"{self.event} -> {self.recipient}"

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def text_for(self, language: str) -> tuple[str, str]:
        if language == "bn":
            return (self.title_bn or self.title, self.body_bn or self.body)
        return (self.title, self.body)


class NotificationPreference(BaseModel):
    """Per-user channel preferences; in-app can never be switched off."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_preference"
    )
    push_enabled = models.BooleanField(default=True)
    email_enabled = models.BooleanField(default=True)
    muted_events = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = _("notification preference")

    def __str__(self) -> str:
        return f"Preferences for {self.user}"

    def channels_for(self, event: str) -> list[str]:
        if event in (self.muted_events or []):
            return [NotificationChannel.IN_APP]
        channels = [NotificationChannel.IN_APP]
        if self.push_enabled:
            channels.append(NotificationChannel.PUSH)
        if self.email_enabled:
            channels.append(NotificationChannel.EMAIL)
        return channels
