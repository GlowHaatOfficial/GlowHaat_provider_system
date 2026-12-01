"""Professional profiles, qualifications and availability (handover doc 8).

* PRO-02 -- recurring availability, specific-date availability, leave and
  blocked periods.
* PRO-03 -- only Owner, Branch Manager or Receptionist may edit availability;
  professionals can view but not change it (enforced in the API layer).
* PRO-07 -- there is deliberately no room/chair/station/resource model.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.models import BaseModel


class Weekday(models.IntegerChoices):
    MONDAY = 0, _("Monday")
    TUESDAY = 1, _("Tuesday")
    WEDNESDAY = 2, _("Wednesday")
    THURSDAY = 3, _("Thursday")
    FRIDAY = 4, _("Friday")
    SATURDAY = 5, _("Saturday")
    SUNDAY = 6, _("Sunday")


class Professional(BaseModel):
    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="professionals"
    )
    branch = models.ForeignKey(
        "organizations.Branch", on_delete=models.CASCADE, related_name="professionals"
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="professional_profile",
        help_text=_("The individual login that executes services, when one exists."),
    )
    display_name = models.CharField(max_length=150)
    specialization = models.CharField(max_length=150, blank=True)
    qualifications = models.TextField(blank=True)
    experience_years = models.PositiveSmallIntegerField(default=0)
    bio = models.TextField(blank=True)
    photo = models.ImageField(upload_to="professionals/photos/", null=True, blank=True)
    services = models.ManyToManyField(
        "catalog.VendorService",
        through="professionals.ProfessionalService",
        related_name="professionals",
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("professional")
        ordering = ("display_name",)
        indexes = [models.Index(fields=["branch", "is_active"])]

    def __str__(self) -> str:
        return f"{self.display_name} ({self.branch.name})"

    def qualified_for(self, vendor_service) -> bool:
        return self.professional_services.filter(
            vendor_service=vendor_service, is_qualified=True
        ).exists()


class ProfessionalService(BaseModel):
    """PRO-01 -- the services this professional is approved to perform."""

    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="professional_services"
    )
    vendor_service = models.ForeignKey(
        "catalog.VendorService", on_delete=models.CASCADE, related_name="professional_links"
    )
    is_qualified = models.BooleanField(default=True)
    # Service-specific rating; used as a tie-break during auto-assignment (8.2).
    rating_average = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    rating_count = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = _("professional service")
        constraints = [
            models.UniqueConstraint(
                fields=["professional", "vendor_service"], name="unique_professional_service"
            )
        ]

    def __str__(self) -> str:
        return f"{self.professional.display_name} - {self.vendor_service.name}"


class AvailabilityRule(BaseModel):
    """Recurring weekly availability."""

    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="availability_rules"
    )
    weekday = models.IntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("availability rule")
        ordering = ("weekday", "start_time")

    def __str__(self) -> str:
        return f"{self.professional.display_name} {self.get_weekday_display()} {self.start_time}-{self.end_time}"

    def clean(self):
        if self.start_time >= self.end_time:
            raise ValidationError({"end_time": _("End time must be after start time.")})


class AvailabilityException(BaseModel):
    """Specific-date availability or leave for one professional."""

    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="availability_exceptions"
    )
    date = models.DateField()
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    is_available = models.BooleanField(
        default=False, help_text=_("False marks leave/closed; True adds extra availability.")
    )
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("availability exception")
        ordering = ("-date",)
        indexes = [models.Index(fields=["professional", "date"])]

    def __str__(self) -> str:
        kind = "available" if self.is_available else "leave"
        return f"{self.professional.display_name} {self.date} ({kind})"

    def clean(self):
        if self.start_time and self.end_time and self.start_time >= self.end_time:
            raise ValidationError({"end_time": _("End time must be after start time.")})


class BlockedPeriod(BaseModel):
    """An explicit block that reduces capacity the same way a booking does (PRO-06)."""

    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="blocked_periods"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        verbose_name = _("blocked period")
        ordering = ("-starts_at",)
        indexes = [models.Index(fields=["professional", "starts_at", "ends_at"])]

    def __str__(self) -> str:
        return f"{self.professional.display_name} blocked {self.starts_at:%Y-%m-%d %H:%M}"

    def clean(self):
        if self.starts_at >= self.ends_at:
            raise ValidationError({"ends_at": _("End must be after start.")})


class AssignmentDecision(BaseModel):
    """Why a professional was chosen (8.2 acceptance: decisions are auditable)."""

    class Method(models.TextChoices):
        CUSTOMER_CHOICE = "customer_choice", _("Customer selected")
        SYSTEM = "system", _("System auto-assignment")
        MANUAL = "manual", _("Manual vendor assignment")
        REASSIGNMENT = "reassignment", _("Manual reassignment")

    booking_service = models.ForeignKey(
        "bookings.BookingService", on_delete=models.CASCADE, related_name="assignment_decisions"
    )
    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="assignment_decisions"
    )
    method = models.CharField(max_length=24, choices=Method.choices)
    pool = models.CharField(max_length=24, blank=True, help_text=_("established or new"))
    considered = models.JSONField(default=list, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.professional.display_name} via {self.method}"
