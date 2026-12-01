"""Booking creation, capacity protection and the OTP execution flow."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.services import issue_otp
from apps.bookings import services as booking_services
from apps.bookings.models import Booking, BookingService
from apps.common.enums import (
    BookingSource,
    BookingStatus,
    OtpPurpose,
    PaymentKind,
    ServiceLineStatus,
)
from apps.payments import services as payment_services
from apps.professionals import services as professional_services
from tests.conftest import make_scope

pytestmark = pytest.mark.django_db


def _line(vendor_service, slot, professional=None, customer_selected=False):
    return booking_services.LineRequest(
        vendor_service=vendor_service,
        start=slot,
        professional=professional,
        customer_selected=customer_selected,
    )


def test_booking_is_confirmed_automatically_and_reserves_the_professional(
    receptionist, branch, customer, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )

    assert booking.status == BookingStatus.CONFIRMED
    assert booking.net_amount == Decimal("1000.00")
    line = booking.services.get()
    assert line.professional == professional
    assert line.expected_duration_minutes == 60
    # The slot is now taken for the full expected duration (PRO-05).
    assert not professional_services.is_free(professional, slot, slot + timedelta(minutes=60))


def test_second_booking_in_the_same_slot_needs_a_second_professional(
    receptionist, branch, customer, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    with pytest.raises(ValidationError):
        booking_services.create_booking(
            scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
        )


def test_two_professionals_allow_two_bookings_in_one_slot(
    receptionist, branch, customer, vendor_service, professional, professional_two, slot
):
    scope = make_scope(receptionist, branch)
    first = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    second = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    assigned = {first.services.get().professional_id, second.services.get().professional_id}
    assert assigned == {professional.id, professional_two.id}


def test_restricted_branch_takes_no_new_bookings(
    receptionist, branch, organization, customer, vendor_service, professional, slot
):
    from apps.common.enums import RestrictionType
    from apps.organizations.services import impose_restriction

    impose_restriction(
        organization=organization,
        branch=branch,
        restriction_type=RestrictionType.COMMISSION_UNPAID,
        reason="unpaid",
    )
    scope = make_scope(receptionist, branch)
    with pytest.raises(ValidationError):
        booking_services.create_booking(
            scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
        )


def test_off_platform_appointment_requires_name_and_phone(
    receptionist, branch, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    with pytest.raises(ValidationError):
        booking_services.create_off_platform_booking(
            scope=scope,
            customer_data={"full_name": "Walk In"},
            lines=[_line(vendor_service, slot)],
            source=BookingSource.WALK_IN,
        )


def test_off_platform_appointment_shares_the_calendar(
    receptionist, branch, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_off_platform_booking(
        scope=scope,
        customer_data={"full_name": "Walk In", "phone": "01999999999", "age": 30},
        lines=[_line(vendor_service, slot)],
        source=BookingSource.WALK_IN,
    )
    assert booking.is_off_platform
    assert not professional_services.is_free(professional, slot, slot + timedelta(minutes=60))


def test_review_required_customer_gets_a_25_percent_advance(
    receptionist, branch, review_required_customer, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=review_required_customer, lines=[_line(vendor_service, slot)]
    )
    assert booking.advance_required is True
    assert booking.advance_amount == Decimal("250.00")


def _run_to_payment_pending(scope, booking, pro_user):
    booking_services.record_arrival(scope=scope, booking=booking)
    line = booking.services.get()
    issued = issue_otp(
        identifier=booking.customer.phone,
        purpose=OtpPurpose.SERVICE_START,
        target=line,
    )
    booking_services.verify_service_otp(user=pro_user, booking_service=line, code=issued.code)
    booking_services.start_service(user=pro_user, booking_service=line)
    booking_services.pause_service(user=pro_user, booking_service=line)
    booking_services.resume_service(user=pro_user, booking_service=line)
    booking_services.finish_service(user=pro_user, booking_service=line)
    return line


def test_full_execution_flow_reaches_payment_pending_then_completed(
    receptionist, branch, customer, vendor_service, professional, pro_user, slot, cash_method
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    line = _run_to_payment_pending(scope, booking, pro_user)

    booking.refresh_from_db()
    line.refresh_from_db()
    assert line.status == ServiceLineStatus.FINISHED
    assert booking.status == BookingStatus.PAYMENT_PENDING
    assert line.otp_verified_at is not None
    assert line.active_seconds is not None
    assert {event.event_type for event in line.timing_events.all()} == {
        "otp_verified",
        "started",
        "paused",
        "resumed",
        "finished",
    }

    # 12.2 -- completion is blocked until full payment is confirmed.
    with pytest.raises(ValidationError):
        booking_services.complete_booking(scope=scope, booking=booking)

    payment_services.record_cash_payment(
        scope=scope, booking=booking, amount=booking.net_amount, kind=PaymentKind.FINAL
    )
    booking_services.complete_booking(scope=scope, booking=booking)
    booking.refresh_from_db()
    assert booking.status == BookingStatus.SERVICE_COMPLETED


def test_service_cannot_start_without_otp(
    receptionist, branch, customer, vendor_service, professional, pro_user, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    booking_services.record_arrival(scope=scope, booking=booking)
    with pytest.raises(ValidationError):
        booking_services.start_service(user=pro_user, booking_service=booking.services.get())


def test_only_the_assigned_professional_may_execute(
    receptionist,
    branch,
    customer,
    vendor_service,
    professional,
    professional_two,
    pro_user_two,
    slot,
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, slot, professional=professional)],
    )
    booking_services.record_arrival(scope=scope, booking=booking)
    line = booking.services.get()
    issued = issue_otp(identifier=customer.phone, purpose=OtpPurpose.SERVICE_START, target=line)
    # EXE-02 -- another professional cannot act on the assigned one's behalf.
    with pytest.raises(PermissionDenied):
        booking_services.verify_service_otp(
            user=pro_user_two, booking_service=line, code=issued.code
        )


def test_receptionist_cannot_execute_a_service(
    receptionist, branch, customer, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    booking_services.record_arrival(scope=scope, booking=booking)
    with pytest.raises(PermissionDenied):
        booking_services.start_service(user=receptionist, booking_service=booking.services.get())


def test_wrong_otp_is_rejected_and_counted(
    receptionist, branch, customer, vendor_service, professional, pro_user, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    booking_services.record_arrival(scope=scope, booking=booking)
    line = booking.services.get()
    issue_otp(identifier=customer.phone, purpose=OtpPurpose.SERVICE_START, target=line)
    with pytest.raises(ValidationError):
        booking_services.verify_service_otp(user=pro_user, booking_service=line, code="000000")


def test_reschedule_into_a_blocked_slot_requires_an_approver(
    receptionist, owner, branch, customer, vendor_service, professional, professional_two, slot
):
    scope = make_scope(receptionist, branch)
    first = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, slot, professional=professional)],
    )
    later = slot + timedelta(hours=3)
    booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, later, professional=professional)],
    )
    # Moving the first booking onto the second one's slot needs approval (9.3).
    with pytest.raises(PermissionDenied):
        booking_services.reschedule_booking(
            scope=scope, booking=first, new_start=later, reason="customer request"
        )
    booking_services.reschedule_booking(
        scope=scope, booking=first, new_start=later, reason="customer request", approver=owner
    )
    change = first.changes.filter(change_type="rescheduled").first()
    assert change.override_required is True
    assert change.approved_by == owner


def test_vendor_cancellation_books_penalty_points_and_refunds(
    receptionist, branch, organization, customer, vendor_service, professional, slot, cash_method
):
    from apps.reliability.models import PenaltyPoint

    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope, customer=customer, lines=[_line(vendor_service, slot)]
    )
    payment_services.record_cash_payment(
        scope=scope, booking=booking, amount=Decimal("250.00"), kind=PaymentKind.ADVANCE
    )
    booking_services.cancel_booking(
        scope=scope, booking=booking, by_vendor=True, reason="staff sick", professional=professional
    )

    booking.refresh_from_db()
    assert booking.status == BookingStatus.CANCELLED_BY_VENDOR
    penalty = PenaltyPoint.objects.get(booking=booking)
    assert penalty.points == 1  # more than 2 hours ahead -> early cancellation
    assert Decimal(booking.amount_paid) == Decimal("0.00")  # advance refunded in full


def test_addon_is_rejected_when_it_would_delay_another_booking(
    receptionist, branch, customer, vendor_service, professional, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, slot, professional=professional)],
    )
    booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, slot + timedelta(minutes=60), professional=professional)],
    )
    # The only qualified professional is busy back-to-back (ADD-05).
    with pytest.raises(ValidationError):
        booking_services.propose_additional_service(
            scope=scope,
            booking=booking,
            vendor_service=vendor_service,
            professional=professional,
            start=slot + timedelta(minutes=60),
        )


def test_addon_needs_customer_confirmation_and_a_second_otp(
    receptionist, branch, customer, vendor_service, professional, professional_two, pro_user, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, slot, professional=professional)],
    )
    request_obj = booking_services.propose_additional_service(
        scope=scope,
        booking=booking,
        vendor_service=vendor_service,
        professional=professional_two,
        start=slot,
    )
    assert request_obj.state == "proposed"

    request_obj, issued = booking_services.confirm_additional_service_by_customer(
        request_obj=request_obj
    )
    line = request_obj.booking_service
    assert line.is_addon is True
    booking.refresh_from_db()
    assert booking.gross_amount == Decimal("2000.00")  # ADD-07 total recalculated

    # The add-on belongs to professional two, so professional one cannot start it.
    with pytest.raises(PermissionDenied):
        booking_services.verify_additional_service_otp(
            user=pro_user, request_obj=request_obj, code=issued.code
        )
    booking_services.verify_additional_service_otp(
        user=professional_two.user, request_obj=request_obj, code=issued.code
    )
    line.refresh_from_db()
    assert line.status == ServiceLineStatus.OTP_VERIFIED


def test_customer_selected_professional_is_never_silently_replaced(
    receptionist, branch, customer, vendor_service, professional, professional_two, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[_line(vendor_service, slot, professional=professional, customer_selected=True)],
    )
    with pytest.raises(ValidationError):
        booking_services.reassign_professional(
            scope=scope,
            booking_service=booking.services.get(),
            professional=professional_two,
            reason="swap",
        )


def test_booking_window_spans_all_line_items(
    receptionist, branch, customer, vendor_service, professional, professional_two, slot
):
    scope = make_scope(receptionist, branch)
    booking = booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[
            _line(vendor_service, slot, professional=professional),
            _line(vendor_service, slot + timedelta(minutes=60), professional=professional_two),
        ],
    )
    assert booking.scheduled_start == slot
    assert booking.scheduled_end == slot + timedelta(minutes=120)
    assert BookingService.objects.filter(booking=booking).count() == 2
    assert Booking.objects.get(id=booking.id).gross_amount == Decimal("2000.00")
