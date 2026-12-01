"""Payment confirmation, commission ageing and settlements (doc 12).

The thresholds (15%, 72h, 3% after 7 days, restriction after 14 days) are read
from ``PlatformConfig`` so GlowHaat can tune them without a deploy.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit import services as audit
from apps.bookings.models import Booking
from apps.common.enums import (
    BookingStatus,
    CollectedBy,
    InvoiceStatus,
    NotificationEvent,
    PaymentKind,
    PaymentMethod,
    PaymentStatus,
    RestrictionType,
    SettlementStatus,
)
from apps.common.models import PlatformConfig
from apps.common.utils import add_business_days, money, percent_of
from apps.organizations.models import Restriction
from apps.organizations.services import impose_restriction, lift_restriction
from apps.payments.models import (
    CommissionInvoice,
    CommissionInvoiceLine,
    CommissionPayment,
    FinancialAdjustment,
    Payment,
    PaymentMethodConfig,
    Settlement,
    SettlementLine,
)


def enabled_payment_methods():
    return PaymentMethodConfig.objects.filter(is_enabled=True)


def commission_percent_for(organization, when=None) -> Decimal:
    """12.5 -- 15% standard, 0% inside the activation-dated waiver window."""
    config = PlatformConfig.load()
    day = (when or timezone.now()).date()
    if (
        organization.waiver_eligible
        and organization.waiver_starts_on
        and organization.waiver_ends_on
        and organization.waiver_starts_on <= day <= organization.waiver_ends_on
    ):
        return Decimal("0")
    return Decimal(config.commission_percent)


# --------------------------------------------------------------------------- #
# Customer payments (12.1, 12.2)
# --------------------------------------------------------------------------- #


def _method_config(method: str) -> PaymentMethodConfig | None:
    return PaymentMethodConfig.objects.filter(method=method, is_enabled=True).first()


@transaction.atomic
def record_cash_payment(
    *, scope, booking: Booking, amount, kind: str = PaymentKind.FINAL, note: str = ""
) -> Payment:
    """12.2 -- a Receptionist (or an independent professional) confirms cash."""
    if _method_config(PaymentMethod.CASH) is None:
        raise ValidationError({"detail": "Cash is not an enabled payment method."})
    amount = money(amount)
    if amount <= 0:
        raise ValidationError({"amount": "Must be positive."})

    payment = Payment.objects.create(
        booking=booking,
        kind=kind,
        method=PaymentMethod.CASH,
        collected_by=CollectedBy.VENDOR_DIRECT,
        amount=amount,
        status=PaymentStatus.CONFIRMED,
        confirmed_at=timezone.now(),
        confirmed_by=scope.membership.user,
        note=note,
    )
    audit.record_from_scope(
        scope,
        action="payment.cash_confirmed",
        obj=payment,
        new_value={"amount": str(amount), "kind": kind, "booking": str(booking.id)},
    )
    _notify_payment(booking, payment)
    return payment


@transaction.atomic
def record_online_payment(
    *,
    booking: Booking,
    amount,
    method: str,
    gateway_reference: str,
    payload: dict | None = None,
    collected_by: str = CollectedBy.GLOWHAAT,
    kind: str = PaymentKind.FINAL,
) -> Payment:
    """Idempotent gateway confirmation: a repeated callback changes nothing (22)."""
    if not gateway_reference:
        raise ValidationError({"gateway_reference": "Required for an online payment."})

    existing = Payment.objects.filter(gateway_reference=gateway_reference).first()
    if existing is not None:
        return existing

    try:
        payment = Payment.objects.create(
            booking=booking,
            kind=kind,
            method=method,
            collected_by=collected_by,
            amount=money(amount),
            status=PaymentStatus.CONFIRMED,
            confirmed_at=timezone.now(),
            gateway_reference=gateway_reference,
            gateway_payload=payload or {},
        )
    except IntegrityError:  # concurrent duplicate callback
        return Payment.objects.get(gateway_reference=gateway_reference)

    audit.record(
        action="payment.online_confirmed",
        organization=booking.organization,
        branch=booking.branch,
        obj=payment,
        new_value={"amount": str(payment.amount), "reference": gateway_reference},
        source="payment_gateway",
    )
    _notify_payment(booking, payment)
    return payment


def _notify_payment(booking: Booking, payment: Payment) -> None:
    from apps.notifications import services as notifications

    notifications.notify_booking(
        booking=booking,
        event=NotificationEvent.PAYMENT_RESULT,
        amount=str(payment.amount),
        method=payment.method,
        status=payment.status,
    )


@transaction.atomic
def refund_booking(*, booking: Booking, reason: str, amount=None) -> Payment | None:
    """12.3 -- vendor/GlowHaat-side cancellation refunds the collected amount in full."""
    collected = Decimal(booking.amount_paid)
    if collected <= 0:
        return None
    refund_amount = money(amount if amount is not None else collected)
    payment = Payment.objects.create(
        booking=booking,
        kind=PaymentKind.REFUND,
        method=PaymentMethod.OTHER,
        collected_by=CollectedBy.GLOWHAAT,
        amount=-refund_amount,
        status=PaymentStatus.CONFIRMED,
        confirmed_at=timezone.now(),
        note=reason[:255],
    )
    audit.record(
        action="payment.refunded",
        organization=booking.organization,
        branch=booking.branch,
        obj=payment,
        new_value={"amount": str(refund_amount)},
        reason=reason,
    )
    return payment


def advance_is_refundable(*, booking: Booking, event: str) -> bool:
    """12.3 table -- when the 25% advance survives, transfers or is refunded.

    ``event`` is one of: customer_cancel, customer_no_show, reschedule_early,
    reschedule_late, vendor_cancel, glowhaat_cancel, provider_unavailable,
    system_error, approved_exception.
    """
    non_refundable = {"customer_cancel", "customer_no_show", "reschedule_late"}
    refundable = {
        "vendor_cancel",
        "glowhaat_cancel",
        "provider_unavailable",
        "system_error",
        "approved_exception",
    }
    if event in non_refundable:
        return False
    if event in refundable:
        return True
    if event == "reschedule_early":
        return False  # transfers to the new slot rather than being refunded
    raise ValidationError({"event": f"Unknown advance event '{event}'."})


# --------------------------------------------------------------------------- #
# Commission (12.5)
# --------------------------------------------------------------------------- #


def _invoice_number(organization, period_date) -> str:
    return f"GH-{period_date:%Y%m%d}-{str(organization.id)[:6]}-{uuid.uuid4().hex[:4]}".upper()


def register_completed_booking(*, booking: Booking) -> None:
    """Called at completion. GlowHaat-collected money nets commission at
    settlement; direct-to-vendor money goes onto the end-of-day invoice."""
    audit.record(
        action="commission.accrued",
        organization=booking.organization,
        branch=booking.branch,
        obj=booking,
        new_value={
            "net_amount": str(booking.net_amount),
            "percent": str(commission_percent_for(booking.organization, booking.completed_at)),
        },
        source="system",
    )


def _direct_payment_bookings(organization, day):
    """Completed bookings whose money the vendor collected directly."""
    return (
        Booking.objects.filter(
            organization=organization,
            status=BookingStatus.SERVICE_COMPLETED,
            completed_at__date=day,
            payments__status=PaymentStatus.CONFIRMED,
            payments__collected_by=CollectedBy.VENDOR_DIRECT,
        )
        .exclude(commission_lines__isnull=False)
        .distinct()
    )


@transaction.atomic
def issue_commission_invoice(*, organization, day=None) -> CommissionInvoice | None:
    """FIN-01/FIN-02 -- end-of-day invoice plus in-app and email notice."""
    config = PlatformConfig.load()
    day = day or timezone.localdate()
    bookings = list(_direct_payment_bookings(organization, day))
    if not bookings:
        return None

    percent = commission_percent_for(organization, timezone.now())
    invoice = CommissionInvoice.objects.create(
        organization=organization,
        invoice_number=_invoice_number(organization, day),
        period_date=day,
        due_at=timezone.now() + timedelta(hours=config.commission_due_hours),
    )

    gross = Decimal("0")
    commission = Decimal("0")
    for booking in bookings:
        line_commission = percent_of(booking.net_amount, percent)
        CommissionInvoiceLine.objects.create(
            invoice=invoice,
            booking=booking,
            booking_value=booking.net_amount,
            commission_amount=line_commission,
            commission_percent=percent,
        )
        gross += Decimal(booking.net_amount)
        commission += line_commission

    invoice.gross_booking_value = money(gross)
    invoice.commission_amount = money(commission)
    invoice.save(update_fields=["gross_booking_value", "commission_amount", "updated_at"])

    if invoice.commission_amount <= 0:
        invoice.status = InvoiceStatus.PAID
        invoice.paid_at = timezone.now()
        invoice.save(update_fields=["status", "paid_at", "updated_at"])
        return invoice

    from apps.notifications import services as notifications

    notifications.notify_organization(
        organization=organization,
        event=NotificationEvent.COMMISSION_INVOICE,
        payload={
            "invoice": invoice.invoice_number,
            "amount": str(invoice.commission_amount),
            "due_at": invoice.due_at.isoformat(),
        },
    )
    audit.record(
        action="commission.invoice_issued",
        organization=organization,
        obj=invoice,
        new_value={"amount": str(invoice.commission_amount)},
        source="system",
    )
    return invoice


@transaction.atomic
def age_invoice(*, invoice: CommissionInvoice) -> CommissionInvoice:
    """FIN-04/FIN-05 -- warning at 72h, one-time late fee at day 7, restriction at day 14."""
    if invoice.status in {InvoiceStatus.PAID, InvoiceStatus.VOID}:
        return invoice

    config = PlatformConfig.load()
    now = timezone.now()
    age_days = (now - invoice.created_at).days
    changed: list[str] = []

    from apps.notifications import services as notifications

    if now >= invoice.due_at and invoice.warned_at is None:
        invoice.warned_at = now
        invoice.status = InvoiceStatus.WARNED
        changed += ["warned_at", "status"]
        notifications.notify_organization(
            organization=invoice.organization,
            event=NotificationEvent.COMMISSION_OVERDUE,
            payload={"invoice": invoice.invoice_number, "stage": "72h"},
        )

    if age_days >= config.commission_late_fee_after_days and invoice.late_fee_applied_at is None:
        # The fee applies once to the OUTSTANDING COMMISSION, not booking value,
        # and never compounds.
        invoice.late_fee_amount = percent_of(
            invoice.commission_amount - invoice.paid_amount, config.commission_late_fee_percent
        )
        invoice.late_fee_applied_at = now
        invoice.status = InvoiceStatus.LATE_FEE_APPLIED
        changed += ["late_fee_amount", "late_fee_applied_at", "status"]
        notifications.notify_organization(
            organization=invoice.organization,
            event=NotificationEvent.COMMISSION_OVERDUE,
            payload={"invoice": invoice.invoice_number, "stage": "7d"},
        )

    if age_days >= config.commission_restriction_after_days and invoice.restricted_at is None:
        invoice.restricted_at = now
        invoice.status = InvoiceStatus.RESTRICTED
        changed += ["restricted_at", "status"]
        impose_restriction(
            organization=invoice.organization,
            restriction_type=RestrictionType.COMMISSION_UNPAID,
            reason=f"Commission invoice {invoice.invoice_number} unpaid for {age_days} days.",
            invoice_id=str(invoice.id),
        )
        notifications.notify_organization(
            organization=invoice.organization,
            event=NotificationEvent.COMMISSION_OVERDUE,
            payload={"invoice": invoice.invoice_number, "stage": "14d"},
        )

    if changed:
        invoice.save(update_fields=[*set(changed), "updated_at"])
        audit.record(
            action="commission.aged",
            organization=invoice.organization,
            obj=invoice,
            new_value={"status": invoice.status, "age_days": age_days},
            source="system",
        )
    return invoice


@transaction.atomic
def pay_commission_invoice(
    *,
    invoice: CommissionInvoice,
    amount,
    method: str,
    gateway_reference: str = "",
    payload: dict | None = None,
    recorded_by=None,
    succeeded: bool = True,
) -> CommissionPayment:
    """FIN-07/FIN-08 -- full successful payment restores automatically; a failed
    or reversed payment must not."""
    if gateway_reference:
        existing = CommissionPayment.objects.filter(gateway_reference=gateway_reference).first()
        if existing is not None:
            return existing

    payment = CommissionPayment.objects.create(
        invoice=invoice,
        amount=money(amount),
        method=method,
        status=PaymentStatus.CONFIRMED if succeeded else PaymentStatus.FAILED,
        gateway_reference=gateway_reference,
        gateway_payload=payload or {},
        paid_at=timezone.now() if succeeded else None,
        recorded_by=recorded_by,
    )
    if not succeeded:
        audit.record(
            action="commission.payment_failed",
            organization=invoice.organization,
            obj=payment,
            new_value={"amount": str(payment.amount)},
        )
        return payment

    paid = invoice.payments.filter(status=PaymentStatus.CONFIRMED).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    invoice.paid_amount = money(paid)

    outstanding = invoice.commission_amount + invoice.late_fee_amount - invoice.paid_amount
    if outstanding <= 0:
        invoice.status = InvoiceStatus.PAID
        invoice.paid_at = timezone.now()
        _restore_after_commission_payment(invoice)
    invoice.save(update_fields=["paid_amount", "status", "paid_at", "updated_at"])

    audit.record(
        action="commission.paid",
        actor=recorded_by,
        organization=invoice.organization,
        obj=invoice,
        new_value={"paid_amount": str(invoice.paid_amount), "status": invoice.status},
    )
    return payment


def _restore_after_commission_payment(invoice: CommissionInvoice) -> None:
    """FIN-07 -- restore visibility and new bookings without manual review."""
    outstanding = CommissionInvoice.objects.filter(
        organization=invoice.organization,
        status__in=[
            InvoiceStatus.RESTRICTED,
            InvoiceStatus.LATE_FEE_APPLIED,
            InvoiceStatus.WARNED,
            InvoiceStatus.DUE,
        ],
    ).exclude(id=invoice.id)
    if outstanding.exists():
        return
    for restriction in Restriction.objects.filter(
        organization=invoice.organization,
        restriction_type=RestrictionType.COMMISSION_UNPAID,
        lifted_at__isnull=True,
    ):
        lift_restriction(restriction=restriction, reason="Commission paid in full")

    from apps.notifications import services as notifications

    notifications.notify_organization(
        organization=invoice.organization,
        event=NotificationEvent.RESTRICTION,
        payload={"state": "restored", "invoice": invoice.invoice_number},
    )


# --------------------------------------------------------------------------- #
# Settlements (12.4)
# --------------------------------------------------------------------------- #


@transaction.atomic
def create_settlement(*, organization, day=None) -> Settlement | None:
    """Net GlowHaat-collected money for one day, payable on the next business day."""
    config = PlatformConfig.load()
    day = day or timezone.localdate()

    bookings = (
        Booking.objects.filter(
            organization=organization,
            status=BookingStatus.SERVICE_COMPLETED,
            completed_at__date=day,
            payments__status=PaymentStatus.CONFIRMED,
            payments__collected_by=CollectedBy.GLOWHAAT,
        )
        .exclude(settlement_lines__isnull=False)
        .distinct()
    )
    if not bookings.exists():
        return None

    settlement = Settlement.objects.create(
        organization=organization,
        period_date=day,
        settle_on=add_business_days(day, config.settlement_business_days),
    )
    percent = commission_percent_for(organization, timezone.now())
    gross = commission_total = refunds = Decimal("0")

    for booking in bookings:
        collected = Decimal(booking.amount_paid)
        if collected <= 0:
            refunds += abs(collected)
            continue
        commission = percent_of(collected, percent)
        SettlementLine.objects.create(
            settlement=settlement,
            booking=booking,
            collected=money(collected),
            commission=commission,
            net=money(collected - commission),
        )
        gross += collected
        commission_total += commission

    settlement.gross_collected = money(gross)
    settlement.commission_deducted = money(commission_total)
    settlement.refunds = money(refunds)
    settlement.net_payable = money(gross - commission_total - refunds)
    settlement.save(
        update_fields=[
            "gross_collected",
            "commission_deducted",
            "refunds",
            "net_payable",
            "updated_at",
        ]
    )
    audit.record(
        action="settlement.created",
        organization=organization,
        obj=settlement,
        new_value={
            "net_payable": str(settlement.net_payable),
            "settle_on": str(settlement.settle_on),
        },
        source="system",
    )
    return settlement


@transaction.atomic
def record_adjustment(*, scope, amount, reason: str, booking=None, invoice=None, approved_by=None):
    """22 -- audited correction; the original record stays traceable."""
    adjustment = FinancialAdjustment.objects.create(
        booking=booking,
        invoice=invoice,
        amount=money(amount),
        reason=reason,
        created_by=scope.membership.user,
        approved_by=approved_by,
    )
    audit.record_from_scope(
        scope,
        action="finance.adjustment_recorded",
        obj=adjustment,
        new_value={"amount": str(adjustment.amount)},
        reason=reason,
        approved_by=approved_by,
    )
    return adjustment


def mark_settlement_paid(*, settlement: Settlement, reference: str = "") -> Settlement:
    settlement.status = SettlementStatus.PAID
    settlement.reference = reference
    settlement.paid_at = timezone.now()
    settlement.save(update_fields=["status", "reference", "paid_at", "updated_at"])
    return settlement
