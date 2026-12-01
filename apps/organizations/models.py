"""Vendor organization, branches, verification and restrictions.

Key product rules (handover doc 4, 6, 19):

* ORG-01/ORG-03 -- one organization is the parent of everything; it starts with
  one approved branch and may request more.
* ONB-04 -- activation needs approved verification, a signed agreement and the
  minimum publishable data.
* 6.2 -- an unverified vendor may complete the whole setup but stays
  unpublished and unbookable until GlowHaat activates it.
* 19.3 -- every restriction disables NEW bookings while confirmed bookings
  stay active.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.common.enums import (
    BranchStatus,
    DocumentStatus,
    DocumentType,
    OnboardingStatus,
    ReliabilityBand,
    RestrictionType,
    VendorType,
)
from apps.common.models import BaseModel


def mask_tail(value: str | None, keep: int = 4) -> str:
    """Mask a sensitive identifier, keeping the last few characters (20.3)."""
    if not value:
        return ""
    tail = value[-keep:]
    return f"{'*' * max(len(value) - keep, 0)}{tail}"


class VendorOrganization(BaseModel):
    legal_name = models.CharField(max_length=200)
    display_name = models.CharField(max_length=200, blank=True)
    vendor_type = models.CharField(
        max_length=16, choices=VendorType.choices, default=VendorType.BUSINESS
    )
    description = models.TextField(blank=True)
    logo = models.ImageField(upload_to="organizations/logos/", null=True, blank=True)
    cover = models.ImageField(upload_to="organizations/covers/", null=True, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)

    primary_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="owned_organizations",
    )

    # Verification identifiers are sensitive: never serialize them raw (20.3).
    trade_licence_number = models.CharField(max_length=64, blank=True)
    owner_nid_number = models.CharField(max_length=64, blank=True)

    onboarding_status = models.CharField(
        max_length=24, choices=OnboardingStatus.choices, default=OnboardingStatus.DRAFT
    )
    assisted_onboarding = models.BooleanField(
        default=False, help_text=_("True when GlowHaat staff drove onboarding (6.1).")
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    # Commission waiver for the first eligible vendors (12.5).
    waiver_eligible = models.BooleanField(default=False)
    waiver_starts_on = models.DateField(null=True, blank=True)
    waiver_ends_on = models.DateField(null=True, blank=True)

    reliability_band = models.CharField(
        max_length=24, choices=ReliabilityBand.choices, default=ReliabilityBand.LIMITED_HISTORY
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("vendor organization")
        verbose_name_plural = _("vendor organizations")
        ordering = ("legal_name",)

    def __str__(self) -> str:
        return self.display_name or self.legal_name

    @property
    def is_independent(self) -> bool:
        return self.vendor_type == VendorType.INDEPENDENT

    @property
    def is_activated(self) -> bool:
        return self.onboarding_status == OnboardingStatus.ACTIVATED

    @property
    def masked_trade_licence(self) -> str:
        return mask_tail(self.trade_licence_number)

    @property
    def masked_owner_nid(self) -> str:
        return mask_tail(self.owner_nid_number)

    def active_restrictions(self):
        return self.restrictions.filter(lifted_at__isnull=True)

    def accepts_new_bookings(self) -> bool:
        return self.is_activated and not self.active_restrictions().exists()


class Branch(BaseModel):
    organization = models.ForeignKey(
        VendorOrganization, on_delete=models.CASCADE, related_name="branches"
    )
    name = models.CharField(max_length=150)
    is_primary = models.BooleanField(default=False)
    status = models.CharField(
        max_length=24, choices=BranchStatus.choices, default=BranchStatus.DRAFT
    )
    address_line = models.CharField(max_length=255, blank=True)
    area = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    postcode = models.CharField(max_length=16, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    # {"sat": [["10:00", "20:00"]], ...} -- operating hours per weekday.
    operating_hours = models.JSONField(default=dict, blank=True)

    requested_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_branches",
    )
    review_note = models.TextField(blank=True)
    closure_note = models.CharField(max_length=255, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    reliability_band = models.CharField(
        max_length=24, choices=ReliabilityBand.choices, default=ReliabilityBand.LIMITED_HISTORY
    )

    class Meta:
        verbose_name = _("branch")
        verbose_name_plural = _("branches")
        ordering = ("organization__legal_name", "name")
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "name"], name="unique_branch_name_per_org"
            )
        ]

    def __str__(self) -> str:
        return f"{self.organization} - {self.name}"

    def active_restrictions(self):
        return Restriction.objects.filter(
            models.Q(branch=self) | models.Q(branch__isnull=True, organization=self.organization),
            lifted_at__isnull=True,
        )

    def accepts_new_bookings(self) -> bool:
        """19.3 -- a restricted or closed branch takes no NEW bookings."""
        if self.status != BranchStatus.ACTIVE:
            return False
        if not self.organization.is_activated:
            return False
        return not self.active_restrictions().exists()

    def is_customer_visible(self) -> bool:
        if self.status != BranchStatus.ACTIVE or not self.organization.is_activated:
            return False
        hiding = {RestrictionType.COMMISSION_UNPAID, RestrictionType.TEMPORARY_CLOSURE}
        return not self.active_restrictions().filter(restriction_type__in=hiding).exists()


class VerificationDocument(BaseModel):
    organization = models.ForeignKey(
        VendorOrganization, on_delete=models.CASCADE, related_name="documents"
    )
    branch = models.ForeignKey(
        Branch, null=True, blank=True, on_delete=models.CASCADE, related_name="documents"
    )
    document_type = models.CharField(max_length=32, choices=DocumentType.choices)
    file = models.FileField(upload_to="organizations/documents/")
    reference_number = models.CharField(max_length=64, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=24, choices=DocumentStatus.choices, default=DocumentStatus.PENDING
    )
    review_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_documents",
    )
    renewal_deadline = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = _("verification document")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.get_document_type_display()} ({self.status})"

    @property
    def masked_reference(self) -> str:
        return mask_tail(self.reference_number)

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_on and self.expires_on < timezone.localdate())


class SettlementAccount(BaseModel):
    class AccountType(models.TextChoices):
        BANK = "bank", _("Bank account")
        MFS = "mfs", _("Mobile financial service")

    organization = models.ForeignKey(
        VendorOrganization, on_delete=models.CASCADE, related_name="settlement_accounts"
    )
    account_type = models.CharField(max_length=8, choices=AccountType.choices)
    account_name = models.CharField(max_length=150)
    account_number = models.CharField(max_length=64)
    bank_name = models.CharField(max_length=150, blank=True)
    bank_branch = models.CharField(max_length=150, blank=True)
    routing_number = models.CharField(max_length=32, blank=True)
    mfs_provider = models.CharField(max_length=50, blank=True)
    is_default = models.BooleanField(default=True)
    is_approved = models.BooleanField(default=False)
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("settlement account")

    def __str__(self) -> str:
        return f"{self.account_name} ({self.get_account_type_display()})"

    @property
    def masked_account_number(self) -> str:
        return mask_tail(self.account_number)


class OnboardingEvent(BaseModel):
    """Audit-friendly status history for the onboarding gate (6.1)."""

    organization = models.ForeignKey(
        VendorOrganization, on_delete=models.CASCADE, related_name="onboarding_events"
    )
    from_status = models.CharField(max_length=24, choices=OnboardingStatus.choices, blank=True)
    to_status = models.CharField(max_length=24, choices=OnboardingStatus.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.from_status or 'new'} -> {self.to_status}"


class Restriction(BaseModel):
    """Why new bookings are currently disabled (19.3)."""

    organization = models.ForeignKey(
        VendorOrganization, on_delete=models.CASCADE, related_name="restrictions"
    )
    branch = models.ForeignKey(
        Branch, null=True, blank=True, on_delete=models.CASCADE, related_name="restrictions"
    )
    restriction_type = models.CharField(max_length=32, choices=RestrictionType.choices)
    reason = models.TextField(blank=True)
    imposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="imposed_restrictions",
    )
    expected_until = models.DateTimeField(null=True, blank=True)
    lifted_at = models.DateTimeField(null=True, blank=True)
    lifted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="lifted_restrictions",
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = _("restriction")
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["organization", "lifted_at"])]

    def __str__(self) -> str:
        return f"{self.get_restriction_type_display()} ({'active' if self.is_active else 'lifted'})"

    @property
    def is_active(self) -> bool:
        return self.lifted_at is None

    @property
    def hides_from_search(self) -> bool:
        return self.restriction_type in {
            RestrictionType.COMMISSION_UNPAID,
            RestrictionType.TEMPORARY_CLOSURE,
        }
