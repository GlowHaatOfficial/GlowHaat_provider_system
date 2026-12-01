"""Booking lifecycle, service execution and add-ons (doc 9, 10, 11).

Every state change here writes a ``BookingChange`` row and an audit entry, and
all capacity checks go through ``apps.professionals.services`` so GlowHaat and
off-platform appointments are treated identically (9.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.audit import services as audit
from apps.bookings.models import (
    AdditionalServiceRequest,
    Booking,
    BookingChange,
    BookingService,
    Customer,
    TimingEvent,
)
from apps.catalog import services as catalog_services
from apps.common.enums import (
    BLOCKING_BOOKING_STATUSES,
    BookingSource,
    BookingStatus,
    NotificationEvent,
    OtpChannel,
    OtpPurpose,
    PenaltyIncident,
    ServiceLineStatus,
    TimingEventType,
)
from apps.common.models import PlatformConfig
from apps.common.utils import money, percent_of
from apps.professionals import services as professional_services
from apps.professionals.models import AssignmentDecision, Professional


@dataclass
class LineRequest:
    vendor_service: object
    start: datetime
    professional: Professional | None = None
    customer_selected: bool = False
    duration_minutes: int | None = None


# --------------------------------------------------------------------------- #
# Money
# --------------------------------------------------------------------------- #


def recalculate_amounts(booking: Booking, *, offer=None, save: bool = True) -> Booking:
    """CAT-11/ADD-07 -- totals and offer eligibility are recomputed, never patched."""
    lines = booking.services.exclude(status=ServiceLineStatus.CANCELLED)
    gross = sum((line.price for line in lines), Decimal("0"))

    chosen = offer if offer is not None else booking.offer
    discount = Decimal("0")
    if chosen is not None:
        quotes = catalog_services.eligible_offers(
            organization=booking.organization,
            branch=booking.branch,
            service_ids=[line.vendor_service_id for line in lines],
            booking_value=gross,
            when=booking.scheduled_start,
        )
        match = next((quote for quote in quotes if quote.offer_id == chosen.id), None)
        if match is None:
            chosen = None  # offer became invalid after an add-on (22)
        else:
            discount = match.discount

    booking.offer = chosen
    booking.gross_amount = money(gross)
    booking.discount_amount = money(discount)
    booking.net_amount = money(gross - discount)

    config = PlatformConfig.load()
    if booking.advance_required:
        booking.advance_amount = percent_of(
            booking.net_amount, config.review_required_advance_percent
        )
    else:
        booking.advance_amount = Decimal("0.00")

    if save:
        booking.save(
            update_fields=[
                "offer",
                "gross_amount",
                "discount_amount",
                "net_amount",
                "advance_amount",
                "updated_at",
            ]
        )
    return booking


# --------------------------------------------------------------------------- #
# Creation
# --------------------------------------------------------------------------- #


def _resolve_professional(*, branch, line: LineRequest, duration: int, allow_override: bool):
    """Customer choice wins; otherwise auto-assign by the approved rule (8.2)."""
    end = line.start + timedelta(minutes=duration)
    if line.professional is not None:
        free = professional_services.is_free(line.professional, line.start, end)
        if not free and not allow_override:
            raise ValidationError(
                {"professional": "Selected professional is not available for the full duration."}
            )
        method = (
            AssignmentDecision.Method.CUSTOMER_CHOICE
            if line.customer_selected
            else AssignmentDecision.Method.MANUAL
        )
        return line.professional, method, [], ""

    professional, considered = professional_services.auto_assign(
        branch=branch,
        vendor_service=line.vendor_service,
        start=line.start,
        duration_minutes=duration,
    )
    if professional is None:
        raise ValidationError(
            {"detail": "No qualified professional is available for the requested slot."}
        )
    pool = next(
        (
            entry.get("pool", "")
            for entry in considered
            if entry.get("professional") == str(professional.id)
        ),
        "",
    )
    return professional, AssignmentDecision.Method.SYSTEM, considered, pool


@transaction.atomic
def create_booking(
    *,
    scope,
    customer: Customer,
    lines: list[LineRequest],
    source: str = BookingSource.GLOWHAAT,
    offer=None,
    note: str = "",
    external_reference: str = "",
    allow_override: bool = False,
    approver=None,
) -> Booking:
    """Automatic confirmation when valid availability exists (CAL-06, Slice B)."""
    if not lines:
        raise ValidationError({"lines": "At least one service is required."})

    branch = scope.branch
    if branch is None:
        raise ValidationError({"detail": "Select a branch before creating a booking."})
    if not branch.accepts_new_bookings():
        raise ValidationError(
            {
                "detail": "This branch cannot take new bookings (restriction, closure or pending activation)."
            }
        )
    if allow_override and approver is None:
        raise PermissionDenied("An override needs a recorded approver (9.3).")

    booking = Booking(
        organization=scope.organization,
        branch=branch,
        customer=customer,
        source=source,
        external_reference=external_reference,
        status=BookingStatus.CONFIRMED,
        scheduled_start=min(line.start for line in lines),
        scheduled_end=min(line.start for line in lines),
        advance_required=customer.advance_payment_required,
        created_by=scope.membership.user,
        note=note,
    )
    booking.save()

    created_lines: list[BookingService] = []
    for line in lines:
        if not line.vendor_service.is_publishable:
            raise ValidationError(
                {"detail": f"'{line.vendor_service.name}' is not published/approved yet."}
            )
        duration = line.duration_minutes or line.vendor_service.duration_for(
            branch=branch, professional=line.professional
        )
        professional, method, considered, pool = _resolve_professional(
            branch=branch, line=line, duration=duration, allow_override=allow_override
        )
        booking_service = BookingService.objects.create(
            booking=booking,
            vendor_service=line.vendor_service,
            professional=professional,
            customer_selected_professional=line.customer_selected,
            scheduled_start=line.start,
            scheduled_end=line.start + timedelta(minutes=duration),
            expected_duration_minutes=duration,
            price=line.vendor_service.price_for(branch=branch, professional=professional),
        )
        AssignmentDecision.objects.create(
            booking_service=booking_service,
            professional=professional,
            method=method,
            pool=pool,
            considered=considered,
            decided_by=scope.membership.user,
        )
        created_lines.append(booking_service)

    booking.recalculate_window()
    recalculate_amounts(booking, offer=offer)

    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.CREATED,
        requested_by=scope.membership.user,
        override_required=allow_override,
        approved_by=approver,
        new_value={
            "status": booking.status,
            "start": booking.scheduled_start.isoformat(),
            "services": [str(line.vendor_service_id) for line in created_lines],
        },
    )
    audit.record_from_scope(
        scope,
        action="booking.created",
        obj=booking,
        new_value={"source": source, "net_amount": str(booking.net_amount)},
    )
    _notify(booking, NotificationEvent.NEW_BOOKING)
    return booking


def create_off_platform_booking(*, scope, customer_data: dict, lines: list[LineRequest], **kwargs):
    """9.2 -- an off-platform appointment reserves capacity exactly like a booking."""
    required = ("full_name", "phone")
    missing = [field for field in required if not customer_data.get(field)]
    if missing:
        raise ValidationError(dict.fromkeys(missing, "Required for an off-platform appointment."))

    customer, _created = Customer.objects.get_or_create(
        organization=scope.organization,
        phone=customer_data["phone"],
        defaults={
            "full_name": customer_data["full_name"],
            "gender": customer_data.get("gender", ""),
            "age": customer_data.get("age"),
        },
    )
    source = kwargs.pop("source", BookingSource.WALK_IN)
    if source == BookingSource.GLOWHAAT:
        raise ValidationError({"source": "Off-platform appointments need a non-GlowHaat source."})
    return create_booking(scope=scope, customer=customer, lines=lines, source=source, **kwargs)


# --------------------------------------------------------------------------- #
# Arrival, OTP and execution (10.4, EXE-01..07)
# --------------------------------------------------------------------------- #


def _notify(booking: Booking, event: str, **context) -> None:
    from apps.notifications import services as notifications

    notifications.notify_booking(booking=booking, event=event, **context)


def _assert_assigned_professional(user, booking_service: BookingService) -> None:
    """EXE-01/EXE-02 -- nobody may execute on the assigned professional's behalf."""
    professional = booking_service.professional
    if professional is None or professional.user_id != getattr(user, "id", None):
        raise PermissionDenied(
            "Only the assigned professional may verify the OTP and control this service."
        )


@transaction.atomic
def record_arrival(*, scope, booking: Booking) -> Booking:
    if booking.status != BookingStatus.CONFIRMED:
        raise ValidationError({"detail": f"Cannot record arrival from '{booking.status}'."})
    booking.status = BookingStatus.CUSTOMER_ARRIVED
    booking.arrived_at = timezone.now()
    booking.save(update_fields=["status", "arrived_at", "updated_at"])
    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.STATUS,
        requested_by=scope.membership.user,
        new_value={"status": booking.status},
    )
    audit.record_from_scope(scope, action="booking.arrival_recorded", obj=booking)
    _notify(booking, NotificationEvent.CUSTOMER_ARRIVED)
    return booking


def issue_service_otp(*, booking_service: BookingService, purpose=OtpPurpose.SERVICE_START):
    """The Customer App presents or receives this code (10.4 step 2)."""
    from apps.accounts import services as account_services

    customer = booking_service.booking.customer
    identifier = customer.phone or customer.email or str(customer.id)
    return account_services.issue_otp(
        identifier=identifier,
        purpose=purpose,
        channel=OtpChannel.CUSTOMER_APP,
        target=booking_service,
    )


@transaction.atomic
def verify_service_otp(*, user, booking_service: BookingService, code: str) -> BookingService:
    from apps.accounts import services as account_services

    _assert_assigned_professional(user, booking_service)
    if booking_service.booking.status not in {
        BookingStatus.CUSTOMER_ARRIVED,
        BookingStatus.IN_SERVICE,
    }:
        raise ValidationError({"detail": "Record customer arrival before starting a service."})
    if booking_service.status != ServiceLineStatus.SCHEDULED:
        raise ValidationError({"detail": f"Line is already '{booking_service.status}'."})

    customer = booking_service.booking.customer
    identifier = customer.phone or customer.email or str(customer.id)
    account_services.verify_otp(
        identifier=identifier,
        purpose=OtpPurpose.SERVICE_START,
        code=code,
        target=booking_service,
        user=user,
    )

    now = timezone.now()
    booking_service.status = ServiceLineStatus.OTP_VERIFIED
    booking_service.otp_verified_at = now
    booking_service.save(update_fields=["status", "otp_verified_at", "updated_at"])
    TimingEvent.objects.create(
        booking_service=booking_service,
        event_type=TimingEventType.OTP_VERIFIED,
        occurred_at=now,
        actor=user,
    )
    audit.record(
        action="service.otp_verified",
        actor=user,
        organization=booking_service.booking.organization,
        branch=booking_service.booking.branch,
        obj=booking_service,
    )
    return booking_service


@transaction.atomic
def start_service(*, user, booking_service: BookingService) -> BookingService:
    _assert_assigned_professional(user, booking_service)
    if booking_service.status != ServiceLineStatus.OTP_VERIFIED:
        raise ValidationError({"detail": "A service cannot start before OTP verification."})

    now = timezone.now()
    booking_service.status = ServiceLineStatus.STARTED
    booking_service.started_at = now
    booking_service.save(update_fields=["status", "started_at", "updated_at"])
    TimingEvent.objects.create(
        booking_service=booking_service,
        event_type=TimingEventType.STARTED,
        occurred_at=now,
        actor=user,
    )

    booking = booking_service.booking
    if booking.status != BookingStatus.IN_SERVICE:
        booking.status = BookingStatus.IN_SERVICE
        booking.save(update_fields=["status", "updated_at"])

    config = PlatformConfig.load()
    late_by = (now - booking_service.scheduled_start).total_seconds() / 60
    if late_by > config.vendor_late_start_minutes:
        # 14 / A.2 punctuality input; the reliability job reads these flags.
        audit.record(
            action="service.late_start",
            actor=user,
            organization=booking.organization,
            branch=booking.branch,
            obj=booking_service,
            new_value={"late_minutes": round(late_by, 1)},
        )
    return booking_service


@transaction.atomic
def pause_service(*, user, booking_service: BookingService) -> BookingService:
    _assert_assigned_professional(user, booking_service)
    if booking_service.status != ServiceLineStatus.STARTED:
        raise ValidationError({"detail": "Only a started service can be paused."})
    now = timezone.now()
    booking_service.status = ServiceLineStatus.PAUSED
    booking_service.paused_since = now
    booking_service.save(update_fields=["status", "paused_since", "updated_at"])
    TimingEvent.objects.create(
        booking_service=booking_service,
        event_type=TimingEventType.PAUSED,
        occurred_at=now,
        actor=user,
    )
    return booking_service


@transaction.atomic
def resume_service(*, user, booking_service: BookingService) -> BookingService:
    _assert_assigned_professional(user, booking_service)
    if booking_service.status != ServiceLineStatus.PAUSED:
        raise ValidationError({"detail": "Only a paused service can be resumed."})
    now = timezone.now()
    if booking_service.paused_since:
        booking_service.paused_seconds += int((now - booking_service.paused_since).total_seconds())
    booking_service.paused_since = None
    booking_service.status = ServiceLineStatus.STARTED
    booking_service.save(update_fields=["status", "paused_since", "paused_seconds", "updated_at"])
    TimingEvent.objects.create(
        booking_service=booking_service,
        event_type=TimingEventType.RESUMED,
        occurred_at=now,
        actor=user,
    )
    return booking_service


@transaction.atomic
def finish_service(*, user, booking_service: BookingService) -> BookingService:
    _assert_assigned_professional(user, booking_service)
    if booking_service.status not in {ServiceLineStatus.STARTED, ServiceLineStatus.PAUSED}:
        raise ValidationError({"detail": "Only a started or paused service can be finished."})

    now = timezone.now()
    if booking_service.status == ServiceLineStatus.PAUSED and booking_service.paused_since:
        booking_service.paused_seconds += int((now - booking_service.paused_since).total_seconds())
        booking_service.paused_since = None
        # 22 -- "professional forgets to pause/resume" stays in history as an
        # anomaly; the vendor cannot rewrite it.
        booking_service.anomaly_flagged = True
        booking_service.anomaly_note = "Finished while paused."

    booking_service.status = ServiceLineStatus.FINISHED
    booking_service.finished_at = now
    booking_service.save(
        update_fields=[
            "status",
            "finished_at",
            "paused_since",
            "paused_seconds",
            "anomaly_flagged",
            "anomaly_note",
            "updated_at",
        ]
    )
    TimingEvent.objects.create(
        booking_service=booking_service,
        event_type=TimingEventType.FINISHED,
        occurred_at=now,
        actor=user,
    )

    booking = booking_service.booking
    if booking.all_services_finished and booking.status == BookingStatus.IN_SERVICE:
        # 10.1 -- "Payment Pending" exists because professionals finish line
        # items before the receptionist confirms the final payment.
        booking.status = BookingStatus.PAYMENT_PENDING
        booking.save(update_fields=["status", "updated_at"])
        _notify(booking, NotificationEvent.PAYMENT_RESULT, stage="payment_pending")
    return booking_service


@transaction.atomic
def complete_booking(*, scope, booking: Booking) -> Booking:
    """Service Completed needs every line finished AND full payment confirmed (12.2)."""
    if not booking.all_services_finished:
        raise ValidationError({"detail": "All service line items must be finished first."})
    if Decimal(booking.amount_paid) < Decimal(booking.net_amount):
        raise ValidationError(
            {
                "detail": "Full payment must be confirmed before completion.",
                "due": str(Decimal(booking.net_amount) - Decimal(booking.amount_paid)),
            }
        )

    from apps.payments import services as payment_services

    booking.status = BookingStatus.SERVICE_COMPLETED
    booking.completed_at = timezone.now()
    booking.save(update_fields=["status", "completed_at", "updated_at"])
    payment_services.register_completed_booking(booking=booking)

    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.STATUS,
        requested_by=scope.membership.user,
        new_value={"status": booking.status},
    )
    audit.record_from_scope(scope, action="booking.completed", obj=booking)
    return booking


# --------------------------------------------------------------------------- #
# Changes: reschedule, cancel, no-show (9.3, 10.2)
# --------------------------------------------------------------------------- #


@transaction.atomic
def reschedule_booking(
    *, scope, booking: Booking, new_start: datetime, reason: str = "", approver=None
) -> Booking:
    if booking.status not in BLOCKING_BOOKING_STATUSES:
        raise ValidationError({"detail": f"Cannot reschedule a '{booking.status}' booking."})

    offset = new_start - booking.scheduled_start
    lines = list(booking.services.exclude(status=ServiceLineStatus.CANCELLED))
    needs_override = False
    for line in lines:
        start = line.scheduled_start + offset
        end = line.scheduled_end + offset
        if line.professional and not professional_services.is_free(
            line.professional, start, end, exclude_booking_service_id=line.id
        ):
            needs_override = True

    if needs_override and approver is None:
        raise PermissionDenied(
            "Moving into blocked or unavailable time needs owner/branch-manager approval (9.3)."
        )

    previous = {
        "start": booking.scheduled_start.isoformat(),
        "end": booking.scheduled_end.isoformat(),
    }
    for line in lines:
        line.scheduled_start += offset
        line.scheduled_end += offset
        line.save(update_fields=["scheduled_start", "scheduled_end", "updated_at"])

    booking.recalculate_window()
    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.RESCHEDULED,
        requested_by=scope.membership.user,
        override_required=needs_override,
        approved_by=approver,
        previous_value=previous,
        new_value={
            "start": booking.scheduled_start.isoformat(),
            "end": booking.scheduled_end.isoformat(),
        },
        reason=reason,
        customer_notified=True,
    )
    audit.record_from_scope(
        scope,
        action="booking.rescheduled",
        obj=booking,
        previous_value=previous,
        new_value={"start": booking.scheduled_start.isoformat()},
        reason=reason,
        approved_by=approver,
        customer_notified=True,
    )
    _notify(booking, NotificationEvent.BOOKING_CHANGED, change="rescheduled")
    return booking


@transaction.atomic
def cancel_booking(
    *, scope, booking: Booking, by_vendor: bool, reason: str = "", professional=None
) -> Booking:
    """15.3 / 14.4 -- a vendor cancellation notifies the customer, refunds any
    collected amount and books penalty points against vendor and professional."""
    if booking.status not in BLOCKING_BOOKING_STATUSES:
        raise ValidationError({"detail": f"Cannot cancel a '{booking.status}' booking."})

    config = PlatformConfig.load()
    hours_ahead = (booking.scheduled_start - timezone.now()).total_seconds() / 3600
    previous_status = booking.status

    booking.status = (
        BookingStatus.CANCELLED_BY_VENDOR if by_vendor else BookingStatus.CANCELLED_BY_CUSTOMER
    )
    booking.cancelled_at = timezone.now()
    booking.cancelled_by = scope.membership.user
    booking.cancellation_reason = reason
    booking.save(
        update_fields=[
            "status",
            "cancelled_at",
            "cancelled_by",
            "cancellation_reason",
            "updated_at",
        ]
    )
    booking.services.exclude(status=ServiceLineStatus.FINISHED).update(
        status=ServiceLineStatus.CANCELLED
    )

    if by_vendor:
        from apps.payments import services as payment_services
        from apps.reliability import services as reliability_services

        incident = (
            PenaltyIncident.EARLY_CANCELLATION
            if hours_ahead >= config.advance_protection_hours
            else PenaltyIncident.LATE_CANCELLATION
        )
        reliability_services.record_penalty(
            organization=booking.organization,
            branch=booking.branch,
            incident=incident,
            booking=booking,
            professional=professional,
            reason=reason,
        )
        # 12.3 -- vendor-side cancellation refunds any collected advance in full.
        payment_services.refund_booking(booking=booking, reason="Vendor cancellation")

    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.CANCELLED,
        requested_by=scope.membership.user,
        previous_value={"status": previous_status},
        new_value={"status": booking.status, "hours_ahead": round(hours_ahead, 2)},
        reason=reason,
        customer_notified=True,
    )
    audit.record_from_scope(
        scope,
        action="booking.cancelled",
        obj=booking,
        previous_value={"status": previous_status},
        new_value={"status": booking.status},
        reason=reason,
        customer_notified=True,
    )
    _notify(booking, NotificationEvent.BOOKING_CHANGED, change="cancelled")
    return booking


@transaction.atomic
def record_customer_no_show(*, scope, booking: Booking, reason: str = "") -> Booking:
    if booking.status not in BLOCKING_BOOKING_STATUSES:
        raise ValidationError({"detail": f"Cannot mark '{booking.status}' as no-show."})
    previous = booking.status
    booking.status = BookingStatus.CUSTOMER_NO_SHOW
    booking.save(update_fields=["status", "updated_at"])
    booking.services.exclude(status=ServiceLineStatus.FINISHED).update(
        status=ServiceLineStatus.CANCELLED
    )
    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.NO_SHOW,
        requested_by=scope.membership.user,
        previous_value={"status": previous},
        new_value={"status": booking.status},
        reason=reason,
    )
    audit.record_from_scope(scope, action="booking.customer_no_show", obj=booking, reason=reason)
    return booking


@transaction.atomic
def reassign_professional(
    *, scope, booking_service: BookingService, professional: Professional, reason: str = ""
) -> BookingService:
    """8.2 step 4-5 -- manual reassignment, never a silent substitution."""
    if booking_service.customer_selected_professional:
        raise ValidationError(
            {
                "detail": "This professional was chosen by the customer; the customer must "
                "pick again or reschedule (22)."
            }
        )
    if not professional.qualified_for(booking_service.vendor_service):
        raise ValidationError({"professional": "Not qualified for this service."})
    if not professional_services.is_free(
        professional,
        booking_service.scheduled_start,
        booking_service.scheduled_end,
        exclude_booking_service_id=booking_service.id,
    ):
        raise ValidationError({"professional": "Not available for the full duration."})

    previous = booking_service.professional
    booking_service.professional = professional
    booking_service.save(update_fields=["professional", "updated_at"])
    AssignmentDecision.objects.create(
        booking_service=booking_service,
        professional=professional,
        method=AssignmentDecision.Method.REASSIGNMENT,
        decided_by=scope.membership.user,
        note=reason,
    )
    BookingChange.objects.create(
        booking=booking_service.booking,
        booking_service=booking_service,
        change_type=BookingChange.ChangeType.REASSIGNED,
        requested_by=scope.membership.user,
        affected_professional=professional,
        previous_value={"professional": str(previous.id) if previous else None},
        new_value={"professional": str(professional.id)},
        reason=reason,
    )
    audit.record_from_scope(
        scope,
        action="booking.professional_reassigned",
        obj=booking_service,
        previous_value={"professional": str(previous.id) if previous else None},
        new_value={"professional": str(professional.id)},
        reason=reason,
    )
    return booking_service


# --------------------------------------------------------------------------- #
# Additional services (11)
# --------------------------------------------------------------------------- #


def _would_delay_another_booking(professional, start: datetime, end: datetime) -> bool:
    """ADD-05 -- never accept an add-on that pushes another confirmed booking."""
    return (
        BookingService.objects.filter(
            professional=professional,
            scheduled_start__lt=end,
            scheduled_end__gt=start,
            booking__status__in=list(BLOCKING_BOOKING_STATUSES),
        )
        .exclude(status=ServiceLineStatus.CANCELLED)
        .exists()
    )


@transaction.atomic
def propose_additional_service(
    *,
    scope,
    booking: Booking,
    vendor_service,
    professional: Professional | None = None,
    start: datetime | None = None,
    initiated_by_customer: bool = False,
) -> AdditionalServiceRequest:
    if booking.status not in {
        BookingStatus.CONFIRMED,
        BookingStatus.CUSTOMER_ARRIVED,
        BookingStatus.IN_SERVICE,
        BookingStatus.PAYMENT_PENDING,
    }:
        raise ValidationError({"detail": "Add-ons are only possible before final payment (11.1)."})
    if not vendor_service.is_publishable:
        raise ValidationError({"detail": "Service is not published/approved."})

    start = start or timezone.now()
    duration = vendor_service.duration_for(branch=booking.branch, professional=professional)
    end = start + timedelta(minutes=duration)

    if professional is not None:
        if not professional.qualified_for(vendor_service):
            raise ValidationError({"professional": "Not qualified for this service."})
        if _would_delay_another_booking(professional, start, end):
            raise ValidationError(
                {"detail": "That professional's next confirmed booking would be delayed (ADD-05)."}
            )
        if not professional_services.is_free(professional, start, end):
            raise ValidationError({"professional": "Not available for the full duration."})
    else:
        professional, _considered = professional_services.auto_assign(
            branch=booking.branch,
            vendor_service=vendor_service,
            start=start,
            duration_minutes=duration,
        )
        if professional is None:
            raise ValidationError(
                {
                    "detail": "No qualified professional can take this add-on without delaying others."
                }
            )

    request_obj = AdditionalServiceRequest.objects.create(
        booking=booking,
        vendor_service=vendor_service,
        professional=professional,
        initiated_by_customer=initiated_by_customer,
        requested_by=scope.membership.user if scope else None,
        proposed_start=start,
        proposed_duration_minutes=duration,
        price=vendor_service.price_for(branch=booking.branch, professional=professional),
    )
    BookingChange.objects.create(
        booking=booking,
        change_type=BookingChange.ChangeType.ADDON_REQUESTED,
        requested_by=request_obj.requested_by,
        affected_professional=professional,
        new_value={
            "service": str(vendor_service.id),
            "start": start.isoformat(),
            "price": str(request_obj.price),
        },
    )
    _notify(booking, NotificationEvent.ADDITIONAL_SERVICE, state="proposed")
    return request_obj


@transaction.atomic
def confirm_additional_service_by_customer(*, request_obj: AdditionalServiceRequest):
    """ADD-03 -- the customer reviews revised scope, price, professional and time."""
    if request_obj.state != AdditionalServiceRequest.State.PROPOSED:
        raise ValidationError({"detail": f"Request is '{request_obj.state}'."})
    request_obj.state = AdditionalServiceRequest.State.CUSTOMER_CONFIRMED
    request_obj.save(update_fields=["state", "updated_at"])

    # ADD-04 -- a second OTP is required before the added service may begin.
    placeholder = BookingService.objects.create(
        booking=request_obj.booking,
        vendor_service=request_obj.vendor_service,
        professional=request_obj.professional,
        scheduled_start=request_obj.proposed_start,
        scheduled_end=request_obj.proposed_start
        + timedelta(minutes=request_obj.proposed_duration_minutes),
        expected_duration_minutes=request_obj.proposed_duration_minutes,
        price=request_obj.price,
        is_addon=True,
        added_at=timezone.now(),
    )
    request_obj.booking_service = placeholder
    request_obj.save(update_fields=["booking_service", "updated_at"])

    request_obj.booking.recalculate_window()
    recalculate_amounts(request_obj.booking)
    issued = issue_service_otp(booking_service=placeholder, purpose=OtpPurpose.ADDITIONAL_SERVICE)
    BookingChange.objects.create(
        booking=request_obj.booking,
        booking_service=placeholder,
        change_type=BookingChange.ChangeType.ADDON_CONFIRMED,
        new_value={"booking_service": str(placeholder.id)},
        customer_notified=True,
    )
    return request_obj, issued


@transaction.atomic
def verify_additional_service_otp(*, user, request_obj: AdditionalServiceRequest, code: str):
    from apps.accounts import services as account_services

    if request_obj.booking_service is None:
        raise ValidationError({"detail": "Customer confirmation is required first."})
    _assert_assigned_professional(user, request_obj.booking_service)

    customer = request_obj.booking.customer
    identifier = customer.phone or customer.email or str(customer.id)
    account_services.verify_otp(
        identifier=identifier,
        purpose=OtpPurpose.ADDITIONAL_SERVICE,
        code=code,
        target=request_obj.booking_service,
        user=user,
    )
    now = timezone.now()
    line = request_obj.booking_service
    line.status = ServiceLineStatus.OTP_VERIFIED
    line.otp_verified_at = now
    line.save(update_fields=["status", "otp_verified_at", "updated_at"])
    TimingEvent.objects.create(
        booking_service=line,
        event_type=TimingEventType.OTP_VERIFIED,
        occurred_at=now,
        actor=user,
    )
    request_obj.state = AdditionalServiceRequest.State.OTP_VERIFIED
    request_obj.save(update_fields=["state", "updated_at"])
    return request_obj
