"""Ratings, reviews, formal complaints and support tickets (doc 15).

* 15.1 -- a review is optional and may come later; a negative review is NOT a
  complaint and never creates a dispute by itself.
* 15.2 -- a formal complaint starts only when the customer contacts GlowHaat,
  within the reporting window (1 hour ordinary / 24 hours severe), and any
  refund is decided after investigation.
* SUP-01..SUP-07 -- ticket workflow, attachments, scoped visibility, GlowHaat
  control of assignment/closure and a 72-hour reopen window.
"""

from __future__ import annotations

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.enums import (
    ComplaintStatus,
    ComplaintType,
    TicketCategory,
    TicketStatus,
)
from apps.common.models import BaseModel, money_field


class Review(BaseModel):
    booking = models.OneToOneField(
        "bookings.Booking", on_delete=models.CASCADE, related_name="review"
    )
    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="reviews"
    )
    branch = models.ForeignKey(
        "organizations.Branch", on_delete=models.CASCADE, related_name="reviews"
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)
    is_published = models.BooleanField(default=True)
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moderated_reviews",
    )
    moderation_note = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("review")
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["organization", "branch", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.rating}/5 for {self.branch.name}"


class ReviewLine(BaseModel):
    """Service- and professional-specific rating breakdown (15.1)."""

    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name="lines")
    booking_service = models.ForeignKey(
        "bookings.BookingService", on_delete=models.CASCADE, related_name="review_lines"
    )
    professional = models.ForeignKey(
        "professionals.Professional",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="review_lines",
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["review", "booking_service"], name="unique_review_line")
        ]

    def __str__(self) -> str:
        return f"{self.rating}/5 {self.booking_service_id}"


class Complaint(BaseModel):
    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.CASCADE, related_name="complaints"
    )
    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="complaints"
    )
    branch = models.ForeignKey(
        "organizations.Branch", on_delete=models.CASCADE, related_name="complaints"
    )
    complaint_type = models.CharField(max_length=24, choices=ComplaintType.choices)
    status = models.CharField(
        max_length=24, choices=ComplaintStatus.choices, default=ComplaintStatus.OPEN
    )
    description = models.TextField()
    raised_at = models.DateTimeField()
    within_window = models.BooleanField(default=True)
    late_acceptance_reason = models.TextField(
        blank=True, help_text=_("15.2 -- required when GlowHaat accepts a late complaint.")
    )
    investigated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="investigated_complaints",
    )
    outcome = models.TextField(blank=True)
    refund_amount = money_field(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("complaint")
        ordering = ("-raised_at",)
        indexes = [models.Index(fields=["organization", "status"])]

    def __str__(self) -> str:
        return f"{self.get_complaint_type_display()} ({self.status})"


class SupportTicket(BaseModel):
    class Priority(models.TextChoices):
        NORMAL = "normal", _("Normal")
        HIGH = "high", _("High")
        CRITICAL = "critical", _("Critical")

    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="tickets"
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tickets",
    )
    category = models.CharField(max_length=24, choices=TicketCategory.choices)
    subject = models.CharField(max_length=200)
    description = models.TextField()
    status = models.CharField(
        max_length=24, choices=TicketStatus.choices, default=TicketStatus.OPEN
    )
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_tickets",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_tickets",
    )
    # SUP-01 -- a ticket may hang off any of these records.
    booking = models.ForeignKey(
        "bookings.Booking", null=True, blank=True, on_delete=models.SET_NULL, related_name="tickets"
    )
    payment = models.ForeignKey(
        "payments.Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="tickets"
    )
    commission_invoice = models.ForeignKey(
        "payments.CommissionInvoice",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tickets",
    )
    professional = models.ForeignKey(
        "professionals.Professional",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tickets",
    )
    review = models.ForeignKey(
        Review, null=True, blank=True, on_delete=models.SET_NULL, related_name="tickets"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    reopened_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("support ticket")
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["organization", "status"])]

    def __str__(self) -> str:
        return f"{self.subject} ({self.status})"


class TicketMessage(BaseModel):
    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    body = models.TextField()
    attachment = models.FileField(upload_to="support/attachments/", null=True, blank=True)
    is_internal = models.BooleanField(
        default=False, help_text=_("GlowHaat-internal note; never shown to the vendor.")
    )

    class Meta:
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"Message on {self.ticket_id}"
