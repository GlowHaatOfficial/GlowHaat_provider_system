"""Hybrid service catalogue, pricing and offers (handover doc 7).

* CAT-01/CAT-02 -- vendors pick from the GlowHaat master catalogue or propose a
  custom service, which stays unpublished until GlowHaat approves it.
* CAT-04 -- a service carries expected duration, price, description, applicable
  branches and eligible professionals.
* CAT-05/CAT-06 -- branch-specific and professional-specific prices, plus fixed,
  percentage, bundle and package offers.
* CAT-09 -- only one offer may ever apply to a booking.
"""

from __future__ import annotations

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.common.enums import OfferType, ServiceApprovalStatus
from apps.common.models import BaseModel, money_field


class MasterServiceCategory(BaseModel):
    name = models.CharField(max_length=100, unique=True)
    name_bn = models.CharField(max_length=100, blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("master service category")
        verbose_name_plural = _("master service categories")
        ordering = ("display_order", "name")

    def __str__(self) -> str:
        return self.name


class MasterService(BaseModel):
    """GlowHaat-maintained approved catalogue entry."""

    category = models.ForeignKey(
        MasterServiceCategory, on_delete=models.PROTECT, related_name="services"
    )
    name = models.CharField(max_length=150)
    name_bn = models.CharField(max_length=150, blank=True)
    description = models.TextField(blank=True)
    default_duration_minutes = models.PositiveIntegerField(
        validators=[MinValueValidator(5)], default=30
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("master service")
        ordering = ("category__display_order", "name")
        constraints = [
            models.UniqueConstraint(fields=["category", "name"], name="unique_master_service")
        ]

    def __str__(self) -> str:
        return f"{self.category.name} / {self.name}"


class VendorService(BaseModel):
    """A service as this vendor sells it."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="services"
    )
    master_service = models.ForeignKey(
        MasterService,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="vendor_services",
        help_text=_("Null for a vendor-proposed custom service."),
    )
    name = models.CharField(max_length=150, help_text=_("Vendor-facing name."))
    name_bn = models.CharField(max_length=150, blank=True)
    description = models.TextField(blank=True)
    base_price = money_field(validators=[MinValueValidator(0)])
    expected_duration_minutes = models.PositiveIntegerField(validators=[MinValueValidator(5)])
    branches = models.ManyToManyField("organizations.Branch", related_name="services", blank=True)
    approval_status = models.CharField(
        max_length=24, choices=ServiceApprovalStatus.choices, default=ServiceApprovalStatus.MASTER
    )
    approval_note = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("vendor service")
        ordering = ("name",)
        indexes = [models.Index(fields=["organization", "is_active"])]

    def __str__(self) -> str:
        return f"{self.name} ({self.organization})"

    @property
    def is_custom(self) -> bool:
        return self.master_service_id is None

    @property
    def is_publishable(self) -> bool:
        """CAT-02 -- a custom service is not bookable before GlowHaat approval."""
        if not self.is_active:
            return False
        if self.approval_status == ServiceApprovalStatus.MASTER:
            return True
        return self.approval_status == ServiceApprovalStatus.APPROVED

    def price_for(self, *, branch=None, professional=None):
        """CAT-05 -- professional price beats branch price beats base price."""
        overrides = list(self.price_overrides.all())
        for override in overrides:
            if professional and override.professional_id == getattr(professional, "id", None):
                return override.price
        for override in overrides:
            if (
                branch
                and override.branch_id == getattr(branch, "id", None)
                and not override.professional_id
            ):
                return override.price
        return self.base_price

    def duration_for(self, *, branch=None, professional=None) -> int:
        overrides = list(self.price_overrides.all())
        for override in overrides:
            if (
                professional
                and override.professional_id == getattr(professional, "id", None)
                and override.duration_minutes
            ):
                return override.duration_minutes
        for override in overrides:
            if (
                branch
                and override.branch_id == getattr(branch, "id", None)
                and not override.professional_id
                and override.duration_minutes
            ):
                return override.duration_minutes
        return self.expected_duration_minutes


class ServicePriceOverride(BaseModel):
    """Branch-specific or professional-specific price/duration (CAT-05)."""

    vendor_service = models.ForeignKey(
        VendorService, on_delete=models.CASCADE, related_name="price_overrides"
    )
    branch = models.ForeignKey(
        "organizations.Branch", null=True, blank=True, on_delete=models.CASCADE
    )
    professional = models.ForeignKey(
        "professionals.Professional", null=True, blank=True, on_delete=models.CASCADE
    )
    price = money_field(validators=[MinValueValidator(0)])
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        verbose_name = _("service price override")
        constraints = [
            models.UniqueConstraint(
                fields=["vendor_service", "branch", "professional"],
                name="unique_service_price_override",
            )
        ]

    def __str__(self) -> str:
        target = self.professional or self.branch or "default"
        return f"{self.vendor_service.name} @ {target}: {self.price}"


class Offer(BaseModel):
    """Vendor offer. Live immediately; GlowHaat may suspend it (CAT-08)."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="offers"
    )
    name = models.CharField(max_length=150)
    name_bn = models.CharField(max_length=150, blank=True)
    offer_type = models.CharField(max_length=16, choices=OfferType.choices)
    value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text=_("Amount for fixed, percent for percentage, total price for package."),
    )
    max_discount_amount = money_field(null=True, blank=True)
    min_booking_value = money_field(null=True, blank=True)
    services = models.ManyToManyField(VendorService, related_name="offers", blank=True)
    branches = models.ManyToManyField("organizations.Branch", related_name="offers", blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    suspended_by_glowhaat = models.BooleanField(default=False)
    suspension_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        verbose_name = _("offer")
        ordering = ("-starts_at",)
        indexes = [models.Index(fields=["organization", "is_active", "starts_at"])]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_offer_type_display()})"

    def is_live(self, when=None) -> bool:
        when = when or timezone.now()
        if not self.is_active or self.suspended_by_glowhaat:
            return False
        if self.starts_at > when:
            return False
        return self.ends_at is None or self.ends_at > when
