"""Penalty points, score snapshots and exclusions (handover doc 13, 14).

Visibility rules are enforced in the API layer:

* 13 -- the vendor app never exposes a customer score or classification, only
  the payment condition on the booking.
* 14.2 -- vendor users see classification + improvement suggestions; the exact
  score, components and inputs are GlowHaat-only.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.enums import PenaltyIncident, ReliabilityBand
from apps.common.models import BaseModel


class PenaltyPoint(BaseModel):
    """14.4 -- 1 / 3 / 5 points, warning at 12, suspension at 20 in 90 days."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="penalty_points"
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="penalty_points",
    )
    professional = models.ForeignKey(
        "professionals.Professional",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="penalty_points",
        help_text=_("Points apply to the responsible professional when identifiable."),
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="penalty_points",
    )
    incident = models.CharField(max_length=24, choices=PenaltyIncident.choices)
    points = models.PositiveSmallIntegerField()
    reason = models.TextField(blank=True)
    occurred_at = models.DateTimeField(db_index=True)

    # Verified emergencies and approved exceptions are excluded by GlowHaat,
    # with an audit record (14.4).
    is_excluded = models.BooleanField(default=False)
    excluded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="excluded_penalties",
    )
    exclusion_reason = models.TextField(blank=True)

    class Meta:
        verbose_name = _("penalty point")
        ordering = ("-occurred_at",)
        indexes = [models.Index(fields=["organization", "occurred_at", "is_excluded"])]

    def __str__(self) -> str:
        return f"{self.get_incident_display()} ({self.points} pts)"


class VendorScoreSnapshot(BaseModel):
    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="score_snapshots"
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="score_snapshots",
        help_text=_("Null for the organization-level score."),
    )
    score = models.PositiveSmallIntegerField()
    band = models.CharField(max_length=24, choices=ReliabilityBand.choices)
    components = models.JSONField(default=dict, blank=True)
    inputs = models.JSONField(default=dict, blank=True)
    eligible_bookings = models.PositiveIntegerField(default=0)
    window_start = models.DateField()
    window_end = models.DateField()

    class Meta:
        verbose_name = _("vendor score snapshot")
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["organization", "branch", "-created_at"])]

    def __str__(self) -> str:
        target = self.branch.name if self.branch else "organization"
        return f"{target}: {self.score} ({self.band})"


class CustomerScoreSnapshot(BaseModel):
    """GlowHaat-only record; never serialized to vendor users (13)."""

    customer = models.ForeignKey(
        "bookings.Customer", on_delete=models.CASCADE, related_name="score_snapshots"
    )
    score = models.PositiveSmallIntegerField()
    band = models.CharField(max_length=24, choices=ReliabilityBand.choices)
    components = models.JSONField(default=dict, blank=True)
    responsible_bookings = models.PositiveIntegerField(default=0)
    window_start = models.DateField()
    window_end = models.DateField()

    class Meta:
        verbose_name = _("customer score snapshot")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.customer}: {self.score} ({self.band})"


class ScoreExclusion(BaseModel):
    """13.3 / A.2.2 -- events that must not count against a score."""

    class Side(models.TextChoices):
        CUSTOMER = "customer", _("Customer score")
        VENDOR = "vendor", _("Vendor score")

    side = models.CharField(max_length=10, choices=Side.choices)
    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.CASCADE, related_name="score_exclusions"
    )
    reason = models.TextField()
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_score_exclusions",
    )

    class Meta:
        verbose_name = _("score exclusion")
        constraints = [
            models.UniqueConstraint(fields=["side", "booking"], name="unique_score_exclusion")
        ]

    def __str__(self) -> str:
        return f"{self.side} exclusion for {self.booking_id}"


class ImprovementSuggestion(BaseModel):
    """14.5 -- evidence-based advice shown instead of the exact score."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization",
        on_delete=models.CASCADE,
        related_name="improvement_suggestions",
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="improvement_suggestions",
    )
    code = models.CharField(max_length=40)
    message = models.CharField(max_length=255)
    message_bn = models.CharField(max_length=255, blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    is_resolved = models.BooleanField(default=False)

    class Meta:
        verbose_name = _("improvement suggestion")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return self.message
