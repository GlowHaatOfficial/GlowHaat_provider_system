"""Abstract bases and the runtime business-rule configuration."""

from __future__ import annotations

import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


class UUIDModel(models.Model):
    """Opaque primary keys: ids travel to the mobile client and to the Customer App."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class BaseModel(UUIDModel, TimeStampedModel):
    class Meta:
        abstract = True


def money_field(**kwargs) -> models.DecimalField:
    kwargs.setdefault("max_digits", 12)
    kwargs.setdefault("decimal_places", 2)
    return models.DecimalField(**kwargs)


class PlatformConfig(BaseModel):
    """Single row of GlowHaat-configurable business rules.

    The product plan is explicit that thresholds must not be "hidden in
    code-only constants" (23.2), so every number the operations team may tune
    lives here and is read through ``PlatformConfig.load()``.
    """

    # --- Commission (12.5) ---
    commission_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=15, help_text=_("Standard marketplace commission.")
    )
    commission_due_hours = models.PositiveIntegerField(default=72)
    commission_late_fee_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=3, help_text=_("One-time, non-compounding.")
    )
    commission_late_fee_after_days = models.PositiveIntegerField(default=7)
    commission_restriction_after_days = models.PositiveIntegerField(default=14)
    launch_waiver_months = models.PositiveIntegerField(default=2)
    launch_waiver_vendor_limit = models.PositiveIntegerField(default=100)

    # --- Payments (12.1 - 12.3) ---
    review_required_advance_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=25
    )
    advance_protection_hours = models.PositiveIntegerField(
        default=2, help_text=_("Reschedule at least this early keeps the advance.")
    )
    settlement_business_days = models.PositiveIntegerField(default=1, help_text=_("T+1."))

    # --- OTP and invitations (5.4, 10.4) ---
    otp_length = models.PositiveSmallIntegerField(default=6)
    otp_ttl_seconds = models.PositiveIntegerField(default=300)
    otp_max_attempts = models.PositiveSmallIntegerField(default=5)
    otp_max_resends = models.PositiveSmallIntegerField(default=3)
    invitation_ttl_hours = models.PositiveIntegerField(default=72)
    min_pin_length = models.PositiveSmallIntegerField(default=6)

    # --- Assignment fairness (8.2) ---
    assignment_window_days = models.PositiveIntegerField(default=90)
    new_professional_booking_threshold = models.PositiveIntegerField(default=5)
    new_professional_allocation_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=20
    )
    max_consecutive_system_assignments = models.PositiveSmallIntegerField(default=2)

    # --- Reliability and penalties (13, 14, A.1, A.2) ---
    score_window_days = models.PositiveIntegerField(default=90)
    customer_late_show_grace_minutes = models.PositiveIntegerField(default=7)
    vendor_late_start_minutes = models.PositiveIntegerField(default=10)
    penalty_warning_points = models.PositiveIntegerField(default=12)
    penalty_suspension_points = models.PositiveIntegerField(default=20)
    penalty_suspension_days = models.PositiveIntegerField(default=7)

    # --- Quality workflows (15) ---
    complaint_window_minutes_ordinary = models.PositiveIntegerField(default=60)
    complaint_window_hours_severe = models.PositiveIntegerField(default=24)
    ticket_reopen_hours = models.PositiveIntegerField(default=72)

    # --- Notifications (18.1) ---
    booking_reminder_hours = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = _("platform configuration")
        verbose_name_plural = _("platform configuration")

    def __str__(self) -> str:
        return f"PlatformConfig(commission={self.commission_percent}%)"

    def save(self, *args, **kwargs):
        if not self.booking_reminder_hours:
            self.booking_reminder_hours = [24, 2]
        if not self.pk and PlatformConfig.objects.exists():
            raise ValidationError(_("Only one PlatformConfig row may exist."))
        return super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> PlatformConfig:
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj
