"""Commission invoice ageing, restriction and automatic restoration (12.5)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.bookings import services as booking_services
from apps.common.enums import (
    InvoiceStatus,
    PaymentKind,
    PaymentMethod,
    RestrictionType,
)
from apps.common.models import PlatformConfig
from apps.organizations.models import Restriction
from apps.payments import services as payment_services
from tests.conftest import make_scope

pytestmark = pytest.mark.django_db


def _completed_direct_booking(scope, customer, vendor_service, slot, pro_user, amount=None):
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[booking_services.LineRequest(vendor_service=vendor_service, start=slot)],
    )
    booking_services.record_arrival(scope=scope, booking=booking)
    line = booking.services.get()
    from apps.accounts.services import issue_otp
    from apps.common.enums import OtpPurpose

    issued = issue_otp(identifier=customer.phone, purpose=OtpPurpose.SERVICE_START, target=line)
    booking_services.verify_service_otp(user=pro_user, booking_service=line, code=issued.code)
    booking_services.start_service(user=pro_user, booking_service=line)
    booking_services.finish_service(user=pro_user, booking_service=line)
    payment_services.record_cash_payment(
        scope=scope,
        booking=booking,
        amount=amount or booking.net_amount,
        kind=PaymentKind.FINAL,
    )
    return booking_services.complete_booking(scope=scope, booking=booking)


def test_waiver_window_means_zero_commission(organization):
    organization.waiver_eligible = True
    organization.waiver_starts_on = timezone.localdate() - timedelta(days=1)
    organization.waiver_ends_on = timezone.localdate() + timedelta(days=30)
    organization.save()
    assert payment_services.commission_percent_for(organization) == Decimal("0")


def test_invoice_charges_15_percent_of_completed_direct_bookings(
    receptionist,
    branch,
    organization,
    customer,
    vendor_service,
    professional,
    pro_user,
    slot,
    cash_method,
):
    scope = make_scope(receptionist, branch)
    _completed_direct_booking(scope, customer, vendor_service, slot, pro_user)

    invoice = payment_services.issue_commission_invoice(organization=organization)
    assert invoice is not None
    assert invoice.gross_booking_value == Decimal("1000.00")
    assert invoice.commission_amount == Decimal("150.00")
    assert invoice.status == InvoiceStatus.DUE
    assert invoice.lines.count() == 1


def test_a_booking_is_only_invoiced_once(
    receptionist,
    branch,
    organization,
    customer,
    vendor_service,
    professional,
    pro_user,
    slot,
    cash_method,
):
    scope = make_scope(receptionist, branch)
    _completed_direct_booking(scope, customer, vendor_service, slot, pro_user)
    payment_services.issue_commission_invoice(organization=organization)
    assert payment_services.issue_commission_invoice(organization=organization) is None


def test_ageing_warns_then_charges_one_late_fee_then_restricts(
    receptionist,
    branch,
    organization,
    customer,
    vendor_service,
    professional,
    pro_user,
    slot,
    cash_method,
):
    scope = make_scope(receptionist, branch)
    _completed_direct_booking(scope, customer, vendor_service, slot, pro_user)
    invoice = payment_services.issue_commission_invoice(organization=organization)
    config = PlatformConfig.load()

    # 72 hours later: warning only.
    invoice.created_at = timezone.now() - timedelta(hours=73)
    invoice.due_at = timezone.now() - timedelta(hours=1)
    invoice.save()
    payment_services.age_invoice(invoice=invoice)
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.WARNED
    assert invoice.late_fee_amount == Decimal("0.00")

    # Day 7: one-time 3% fee on the outstanding commission, not the booking value.
    invoice.created_at = timezone.now() - timedelta(days=8)
    invoice.save()
    payment_services.age_invoice(invoice=invoice)
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.LATE_FEE_APPLIED
    assert invoice.late_fee_amount == Decimal("4.50")  # 3% of 150

    applied_at = invoice.late_fee_applied_at
    payment_services.age_invoice(invoice=invoice)
    invoice.refresh_from_db()
    assert invoice.late_fee_amount == Decimal("4.50")  # never compounds
    assert invoice.late_fee_applied_at == applied_at

    # Day 14: visibility and new bookings are disabled, existing ones survive.
    invoice.created_at = timezone.now() - timedelta(days=15)
    invoice.save()
    payment_services.age_invoice(invoice=invoice)
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.RESTRICTED
    assert Restriction.objects.filter(
        organization=organization,
        restriction_type=RestrictionType.COMMISSION_UNPAID,
        lifted_at__isnull=True,
    ).exists()
    branch.refresh_from_db()
    assert branch.accepts_new_bookings() is False
    assert branch.is_customer_visible() is False
    assert config.commission_restriction_after_days == 14


def test_full_payment_restores_automatically_but_a_failed_one_does_not(
    receptionist,
    branch,
    organization,
    customer,
    vendor_service,
    professional,
    pro_user,
    slot,
    cash_method,
):
    scope = make_scope(receptionist, branch)
    _completed_direct_booking(scope, customer, vendor_service, slot, pro_user)
    invoice = payment_services.issue_commission_invoice(organization=organization)
    invoice.created_at = timezone.now() - timedelta(days=15)
    invoice.save()
    payment_services.age_invoice(invoice=invoice)
    invoice.refresh_from_db()
    total = invoice.commission_amount + invoice.late_fee_amount

    # FIN-08 -- a failed payment must not restore anything.
    payment_services.pay_commission_invoice(
        invoice=invoice,
        amount=total,
        method=PaymentMethod.MFS,
        gateway_reference="failed-1",
        succeeded=False,
    )
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.RESTRICTED

    payment_services.pay_commission_invoice(
        invoice=invoice, amount=total, method=PaymentMethod.MFS, gateway_reference="ok-1"
    )
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.PAID
    assert not Restriction.objects.filter(
        organization=organization,
        restriction_type=RestrictionType.COMMISSION_UNPAID,
        lifted_at__isnull=True,
    ).exists()
    branch.refresh_from_db()
    assert branch.accepts_new_bookings() is True


def test_repeated_gateway_callback_does_not_duplicate_a_payment(
    receptionist, branch, customer, vendor_service, professional, slot, cash_method
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[booking_services.LineRequest(vendor_service=vendor_service, start=slot)],
    )
    first = payment_services.record_online_payment(
        booking=booking,
        amount=Decimal("1000.00"),
        method=PaymentMethod.MFS,
        gateway_reference="txn-123",
    )
    second = payment_services.record_online_payment(
        booking=booking,
        amount=Decimal("1000.00"),
        method=PaymentMethod.MFS,
        gateway_reference="txn-123",
    )
    assert first.id == second.id
    assert booking.payments.count() == 1


def test_advance_refund_rules_follow_the_12_3_table():
    from apps.bookings.models import Booking

    booking = Booking()
    assert payment_services.advance_is_refundable(booking=booking, event="customer_cancel") is False
    assert (
        payment_services.advance_is_refundable(booking=booking, event="customer_no_show") is False
    )
    assert payment_services.advance_is_refundable(booking=booking, event="reschedule_late") is False
    assert payment_services.advance_is_refundable(booking=booking, event="vendor_cancel") is True
    assert payment_services.advance_is_refundable(booking=booking, event="system_error") is True


def test_settlement_nets_commission_from_glowhaat_collected_money(
    receptionist, branch, organization, customer, vendor_service, professional, pro_user, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[booking_services.LineRequest(vendor_service=vendor_service, start=slot)],
    )
    booking_services.record_arrival(scope=scope, booking=booking)
    line = booking.services.get()
    from apps.accounts.services import issue_otp
    from apps.common.enums import OtpPurpose

    issued = issue_otp(identifier=customer.phone, purpose=OtpPurpose.SERVICE_START, target=line)
    booking_services.verify_service_otp(user=pro_user, booking_service=line, code=issued.code)
    booking_services.start_service(user=pro_user, booking_service=line)
    booking_services.finish_service(user=pro_user, booking_service=line)
    payment_services.record_online_payment(
        booking=booking,
        amount=Decimal("1000.00"),
        method=PaymentMethod.MFS,
        gateway_reference="txn-settle-1",
    )
    booking_services.complete_booking(scope=scope, booking=booking)

    settlement = payment_services.create_settlement(organization=organization)
    assert settlement is not None
    assert settlement.gross_collected == Decimal("1000.00")
    assert settlement.commission_deducted == Decimal("150.00")
    assert settlement.net_payable == Decimal("850.00")
    assert settlement.settle_on > settlement.period_date
