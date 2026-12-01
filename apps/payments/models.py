"""Payments, commission invoices and settlements (handover doc 12).

* 12.2 -- the active payment-method list is configurable, not hard-coded.
* 12.4 -- GlowHaat-collected money settles T+1 after clearance, net of
  commission, deductions, refunds and chargebacks.
* 12.5 -- direct-to-vendor payments create an end-of-day commission invoice:
  due in 72h, warning, one-time 3% late fee after 7 days, restriction after 14
  days, automatic restoration after successful full payment.
* 22 -- a repeated gateway callback must not duplicate payment, commission,
  settlement or completion, hence the unique gateway reference.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.enums import (
    CollectedBy,
    InvoiceStatus,
    PaymentKind,
    PaymentMethod,
    PaymentStatus,
    SettlementStatus,
)
from apps.common.models import BaseModel, money_field


class PaymentMethodConfig(BaseModel):
    """GlowHaat-configurable list of active payment channels (12.2)."""

    method = models.CharField(max_length=16, choices=PaymentMethod.choices, unique=True)
    label = models.CharField(max_length=60)
    label_bn = models.CharField(max_length=60, blank=True)
    is_enabled = models.BooleanField(default=True)
    requires_online_verification = models.BooleanField(default=False)
    collected_by = models.CharField(
        max_length=16, choices=CollectedBy.choices, default=CollectedBy.VENDOR_DIRECT
    )
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = _("payment method")
        ordering = ("display_order", "method")

    def __str__(self) -> str:
        return f"{self.label} ({'on' if self.is_enabled else 'off'})"


class Payment(BaseModel):
    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.PROTECT, related_name="payments"
    )
    kind = models.CharField(max_length=16, choices=PaymentKind.choices)
    method = models.CharField(max_length=16, choices=PaymentMethod.choices)
    collected_by = models.CharField(
        max_length=16, choices=CollectedBy.choices, default=CollectedBy.VENDOR_DIRECT
    )
    amount = money_field()
    status = models.CharField(
        max_length=16, choices=PaymentStatus.choices, default=PaymentStatus.PENDING
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="confirmed_payments",
    )
    gateway_reference = models.CharField(max_length=120, blank=True)
    gateway_payload = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("payment")
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["gateway_reference"],
                condition=~models.Q(gateway_reference=""),
                name="unique_gateway_reference",
            )
        ]
        indexes = [models.Index(fields=["booking", "status"])]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.amount} ({self.status})"


class CommissionInvoice(BaseModel):
    """One end-of-day invoice per organization/branch for direct payments."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization",
        on_delete=models.CASCADE,
        related_name="commission_invoices",
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="commission_invoices",
    )
    invoice_number = models.CharField(max_length=32, unique=True)
    period_date = models.DateField(db_index=True)
    gross_booking_value = money_field(default=0)
    commission_amount = money_field(default=0)
    late_fee_amount = money_field(default=0)
    paid_amount = money_field(default=0)
    status = models.CharField(
        max_length=24, choices=InvoiceStatus.choices, default=InvoiceStatus.DUE
    )
    due_at = models.DateTimeField()
    warned_at = models.DateTimeField(null=True, blank=True)
    late_fee_applied_at = models.DateTimeField(null=True, blank=True)
    restricted_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("commission invoice")
        ordering = ("-period_date",)
        indexes = [models.Index(fields=["organization", "status"])]

    def __str__(self) -> str:
        return f"{self.invoice_number} ({self.status})"

    @property
    def total_due(self):
        return self.commission_amount + self.late_fee_amount - self.paid_amount

    @property
    def is_settled(self) -> bool:
        return self.status == InvoiceStatus.PAID


class CommissionInvoiceLine(BaseModel):
    invoice = models.ForeignKey(CommissionInvoice, on_delete=models.CASCADE, related_name="lines")
    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.PROTECT, related_name="commission_lines"
    )
    booking_value = money_field()
    commission_amount = money_field()
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["invoice", "booking"], name="unique_invoice_booking_line"
            ),
            # A completed booking is invoiced once, ever.
            models.UniqueConstraint(fields=["booking"], name="unique_booking_commission"),
        ]

    def __str__(self) -> str:
        return f"{self.booking_id}: {self.commission_amount}"


class CommissionPayment(BaseModel):
    invoice = models.ForeignKey(
        CommissionInvoice, on_delete=models.CASCADE, related_name="payments"
    )
    amount = money_field()
    method = models.CharField(max_length=16, choices=PaymentMethod.choices)
    status = models.CharField(
        max_length=16, choices=PaymentStatus.choices, default=PaymentStatus.PENDING
    )
    gateway_reference = models.CharField(max_length=120, blank=True)
    gateway_payload = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["gateway_reference"],
                condition=~models.Q(gateway_reference=""),
                name="unique_commission_gateway_reference",
            )
        ]

    def __str__(self) -> str:
        return f"{self.amount} for {self.invoice.invoice_number}"


class Settlement(BaseModel):
    """T+1 payout of GlowHaat-collected money (12.4)."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="settlements"
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="settlements",
    )
    period_date = models.DateField(db_index=True)
    settle_on = models.DateField()
    gross_collected = money_field(default=0)
    commission_deducted = money_field(default=0)
    refunds = money_field(default=0)
    other_deductions = money_field(default=0)
    net_payable = money_field(default=0)
    status = models.CharField(
        max_length=16, choices=SettlementStatus.choices, default=SettlementStatus.SCHEDULED
    )
    reference = models.CharField(max_length=64, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    hold_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("settlement")
        ordering = ("-period_date",)
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "branch", "period_date"],
                name="unique_settlement_period",
            )
        ]

    def __str__(self) -> str:
        return f"{self.organization} {self.period_date} -> {self.net_payable}"


class SettlementLine(BaseModel):
    settlement = models.ForeignKey(Settlement, on_delete=models.CASCADE, related_name="lines")
    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.PROTECT, related_name="settlement_lines"
    )
    collected = money_field()
    commission = money_field()
    net = money_field()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["settlement", "booking"], name="unique_settlement_booking"
            )
        ]

    def __str__(self) -> str:
        return f"{self.booking_id}: {self.net}"


class FinancialAdjustment(BaseModel):
    """22 -- a wrong cash entry is corrected by an audited adjustment, never a rewrite."""

    booking = models.ForeignKey(
        "bookings.Booking",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="adjustments",
    )
    invoice = models.ForeignKey(
        CommissionInvoice,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="adjustments",
    )
    amount = money_field(help_text=_("Signed amount: negative reduces the recorded total."))
    reason = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_adjustments",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_adjustments",
    )

    class Meta:
        verbose_name = _("financial adjustment")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.amount} ({self.reason[:40]})"
