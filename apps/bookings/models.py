"""Unified calendar, bookings, service line items and timing (doc 9, 10, 11).

Design notes:

* 9.1 mandates ONE operational calendar, so GlowHaat bookings and off-platform
  appointments are the same ``Booking`` rows distinguished by ``source``.
  Capacity maths therefore cannot miss an off-platform block.
* Each service line item carries its own professional, OTP state, expected
  duration, actual timing and status (10.3).
* Price and expected duration are snapshotted on the line item: changing a
  service later must not rewrite history (22, CAT acceptance).
* Timing events are append-only (EXE-05): vendor users can never overwrite the
  original record; GlowHaat may only exclude it from analytics (EXE-06/07).
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.enums import (
    BookingSource,
    BookingStatus,
    ServiceLineStatus,
    TimingEventType,
)
from apps.common.models import BaseModel, money_field


class Customer(BaseModel):
    """Vendor-facing customer record.

    For GlowHaat customers this mirrors the platform profile and is read-only to
    vendors (16). Off-platform appointments create a local record with the
    operationally required fields only (9.2).
    """

    class Gender(models.TextChoices):
        FEMALE = "female", _("Female")
        MALE = "male", _("Male")
        OTHER = "other", _("Other")
        UNDISCLOSED = "undisclosed", _("Undisclosed")

    organization = models.ForeignKey(
        "organizations.VendorOrganization",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="customers",
        help_text=_("Set for off-platform records; null for GlowHaat customers."),
    )
    platform_customer_id = models.CharField(
        max_length=64, blank=True, db_index=True, help_text=_("Customer App id, when applicable.")
    )
    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    gender = models.CharField(max_length=16, choices=Gender.choices, blank=True)
    age = models.PositiveSmallIntegerField(null=True, blank=True)

    # 13.2 -- the vendor app may know only the payment condition, never the
    # customer reliability score or classification.
    advance_payment_required = models.BooleanField(default=False)

    class Meta:
        verbose_name = _("customer")
        indexes = [models.Index(fields=["organization", "phone"])]

    def __str__(self) -> str:
        return self.full_name

    @property
    def is_platform_customer(self) -> bool:
        return bool(self.platform_customer_id)


class Booking(BaseModel):
    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="bookings"
    )
    branch = models.ForeignKey(
        "organizations.Branch", on_delete=models.CASCADE, related_name="bookings"
    )
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="bookings")
    source = models.CharField(
        max_length=16, choices=BookingSource.choices, default=BookingSource.GLOWHAAT
    )
    external_reference = models.CharField(
        max_length=64, blank=True, db_index=True, help_text=_("Customer App booking reference.")
    )
    status = models.CharField(
        max_length=24, choices=BookingStatus.choices, default=BookingStatus.CONFIRMED
    )
    scheduled_start = models.DateTimeField(db_index=True)
    scheduled_end = models.DateTimeField()

    # Money snapshot; recalculated whenever lines or the selected offer change.
    gross_amount = money_field(default=0)
    discount_amount = money_field(default=0)
    net_amount = money_field(default=0)
    offer = models.ForeignKey(
        "catalog.Offer",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bookings",
        help_text=_("CAT-09: at most one offer per booking."),
    )
    advance_required = models.BooleanField(default=False)
    advance_amount = money_field(default=0)

    arrived_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cancelled_bookings",
    )
    cancellation_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_bookings",
    )
    note = models.TextField(blank=True)

    class Meta:
        verbose_name = _("booking")
        ordering = ("-scheduled_start",)
        indexes = [
            models.Index(fields=["branch", "scheduled_start"]),
            models.Index(fields=["organization", "status"]),
            models.Index(fields=["status", "scheduled_start"]),
        ]

    def __str__(self) -> str:
        return f"{self.customer.full_name} @ {self.scheduled_start:%Y-%m-%d %H:%M} ({self.status})"

    @property
    def is_off_platform(self) -> bool:
        return self.source != BookingSource.GLOWHAAT

    @property
    def amount_due(self):
        return self.net_amount - self.amount_paid

    @property
    def amount_paid(self):
        from apps.common.enums import PaymentStatus  # local import avoids a cycle

        total = self.payments.filter(status=PaymentStatus.CONFIRMED).aggregate(
            total=models.Sum("amount")
        )["total"]
        return total or 0

    @property
    def all_services_finished(self) -> bool:
        lines = self.services.exclude(status=ServiceLineStatus.CANCELLED)
        return lines.exists() and not lines.exclude(status=ServiceLineStatus.FINISHED).exists()

    def recalculate_window(self) -> None:
        """Keep the booking window equal to the span of its live line items."""
        lines = self.services.exclude(status=ServiceLineStatus.CANCELLED)
        aggregate = lines.aggregate(
            first=models.Min("scheduled_start"), last=models.Max("scheduled_end")
        )
        if aggregate["first"] and aggregate["last"]:
            self.scheduled_start = aggregate["first"]
            self.scheduled_end = aggregate["last"]
            self.save(update_fields=["scheduled_start", "scheduled_end", "updated_at"])


class BookingService(BaseModel):
    """One service line item inside a booking (10.3)."""

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="services")
    vendor_service = models.ForeignKey(
        "catalog.VendorService", on_delete=models.PROTECT, related_name="booking_lines"
    )
    professional = models.ForeignKey(
        "professionals.Professional",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="booking_lines",
    )
    customer_selected_professional = models.BooleanField(
        default=False, help_text=_("8.2/22: never silently substitute a chosen professional.")
    )
    scheduled_start = models.DateTimeField(db_index=True)
    scheduled_end = models.DateTimeField()
    expected_duration_minutes = models.PositiveIntegerField()
    price = money_field()
    status = models.CharField(
        max_length=16, choices=ServiceLineStatus.choices, default=ServiceLineStatus.SCHEDULED
    )

    otp_verified_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    paused_seconds = models.PositiveIntegerField(default=0)
    paused_since = models.DateTimeField(null=True, blank=True)

    is_addon = models.BooleanField(default=False)
    added_at = models.DateTimeField(null=True, blank=True)

    # EXE-06/EXE-07 -- anomalies stay in history but can be excluded from
    # analytics, and only GlowHaat may decide that.
    anomaly_flagged = models.BooleanField(default=False)
    anomaly_note = models.CharField(max_length=255, blank=True)
    excluded_from_analytics = models.BooleanField(default=False)
    excluded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="excluded_booking_services",
    )

    class Meta:
        verbose_name = _("booking service")
        ordering = ("scheduled_start",)
        indexes = [
            models.Index(fields=["professional", "scheduled_start", "scheduled_end"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self) -> str:
        return f"{self.vendor_service.name} ({self.status})"

    @property
    def elapsed_seconds(self) -> int | None:
        """Total elapsed duration including pauses (EXE-03)."""
        if not self.started_at:
            return None
        end = self.finished_at or self.scheduled_end
        return int((end - self.started_at).total_seconds())

    @property
    def active_seconds(self) -> int | None:
        """Active duration excluding paused time (EXE-04)."""
        elapsed = self.elapsed_seconds
        if elapsed is None:
            return None
        return max(elapsed - self.paused_seconds, 0)

    @property
    def duration_variance_minutes(self) -> float | None:
        active = self.active_seconds
        if active is None:
            return None
        return round(active / 60 - self.expected_duration_minutes, 2)

    def expected_end(self):
        return self.scheduled_start + timedelta(minutes=self.expected_duration_minutes)


class TimingEvent(BaseModel):
    """Append-only execution timeline for a service line item (EXE-03, EXE-05)."""

    booking_service = models.ForeignKey(
        BookingService, on_delete=models.CASCADE, related_name="timing_events"
    )
    event_type = models.CharField(max_length=16, choices=TimingEventType.choices)
    occurred_at = models.DateTimeField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = _("timing event")
        ordering = ("occurred_at",)

    def __str__(self) -> str:
        return f"{self.event_type} @ {self.occurred_at:%H:%M:%S}"


class BookingChange(BaseModel):
    """Complete change history, including override approvals (9.3, CAL-07)."""

    class ChangeType(models.TextChoices):
        CREATED = "created", _("Created")
        RESCHEDULED = "rescheduled", _("Rescheduled")
        CANCELLED = "cancelled", _("Cancelled")
        NO_SHOW = "no_show", _("No-show recorded")
        ASSIGNED = "assigned", _("Professional assigned")
        REASSIGNED = "reassigned", _("Professional reassigned")
        ADDON_REQUESTED = "addon_requested", _("Additional service requested")
        ADDON_CONFIRMED = "addon_confirmed", _("Additional service confirmed")
        STATUS = "status", _("Status change")

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="changes")
    booking_service = models.ForeignKey(
        BookingService, null=True, blank=True, on_delete=models.CASCADE, related_name="changes"
    )
    change_type = models.CharField(max_length=24, choices=ChangeType.choices)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="requested_booking_changes",
    )
    # 9.3 -- moving into blocked/unavailable time needs an approver on record.
    override_required = models.BooleanField(default=False)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_booking_changes",
    )
    affected_professional = models.ForeignKey(
        "professionals.Professional",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="booking_changes",
    )
    previous_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    reason = models.TextField(blank=True)
    customer_notified = models.BooleanField(default=False)

    class Meta:
        verbose_name = _("booking change")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.change_type} on {self.booking_id}"


class AdditionalServiceRequest(BaseModel):
    """Add-on request awaiting customer confirmation and a second OTP (11)."""

    class State(models.TextChoices):
        PROPOSED = "proposed", _("Proposed")
        CUSTOMER_CONFIRMED = "customer_confirmed", _("Customer confirmed")
        OTP_VERIFIED = "otp_verified", _("OTP verified")
        REJECTED = "rejected", _("Rejected")
        CANCELLED = "cancelled", _("Cancelled")

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="addon_requests")
    vendor_service = models.ForeignKey(
        "catalog.VendorService", on_delete=models.PROTECT, related_name="addon_requests"
    )
    professional = models.ForeignKey(
        "professionals.Professional",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="addon_requests",
    )
    booking_service = models.OneToOneField(
        BookingService,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="addon_request",
    )
    initiated_by_customer = models.BooleanField(default=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    proposed_start = models.DateTimeField()
    proposed_duration_minutes = models.PositiveIntegerField()
    price = money_field()
    state = models.CharField(max_length=24, choices=State.choices, default=State.PROPOSED)
    rejection_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("additional service request")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.vendor_service.name} add-on ({self.state})"
