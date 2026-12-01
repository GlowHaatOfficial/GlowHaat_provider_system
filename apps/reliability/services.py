"""Penalty enforcement and score recalculation from live data."""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.audit import services as audit
from apps.bookings.models import Booking, BookingService
from apps.common.enums import (
    PENALTY_POINTS,
    BookingStatus,
    ComplaintStatus,
    InvoiceStatus,
    NotificationEvent,
    RestrictionType,
    ServiceLineStatus,
)
from apps.common.models import PlatformConfig
from apps.organizations.models import Branch
from apps.organizations.services import impose_restriction
from apps.payments.models import CommissionInvoice
from apps.reliability import formulas
from apps.reliability.models import (
    ImprovementSuggestion,
    PenaltyPoint,
    ScoreExclusion,
    VendorScoreSnapshot,
)
from apps.reviews.models import Complaint

SUGGESTIONS = {
    "late_cancellations": "Reduce late booking cancellations.",
    "availability_accuracy": "Update professional availability more accurately.",
    "on_time_starts": "Improve on-time service starts.",
    "commission_overdue": "Resolve overdue commission invoices.",
    "otp_workflow": "Follow OTP and service-status workflows consistently.",
    "complaints": "Review substantiated complaint patterns.",
}


@transaction.atomic
def record_penalty(
    *, organization, incident: str, branch=None, professional=None, booking=None, reason: str = ""
) -> PenaltyPoint:
    """14.4 -- book points, then apply the warning/suspension thresholds."""
    config = PlatformConfig.load()
    penalty = PenaltyPoint.objects.create(
        organization=organization,
        branch=branch,
        professional=professional,
        booking=booking,
        incident=incident,
        points=PENALTY_POINTS[incident],
        reason=reason,
        occurred_at=timezone.now(),
    )
    audit.record(
        action="penalty.recorded",
        organization=organization,
        branch=branch,
        obj=penalty,
        new_value={"incident": incident, "points": penalty.points},
        reason=reason,
        source="system",
    )

    total = active_penalty_points(organization=organization, branch=branch)
    from apps.notifications import services as notifications

    if total >= config.penalty_suspension_points:
        impose_restriction(
            organization=organization,
            branch=branch,
            restriction_type=RestrictionType.PENALTY_SUSPENSION,
            reason=f"{total} penalty points in the rolling {config.score_window_days}-day window.",
            points=total,
        )
        notifications.notify_organization(
            organization=organization,
            event=NotificationEvent.RESTRICTION,
            payload={"state": "suspended", "points": total},
        )
    elif total >= config.penalty_warning_points:
        notifications.notify_organization(
            organization=organization,
            event=NotificationEvent.RESTRICTION,
            payload={"state": "warning", "points": total},
        )
    return penalty


def active_penalty_points(*, organization, branch=None) -> int:
    config = PlatformConfig.load()
    since = timezone.now() - timedelta(days=config.score_window_days)
    queryset = PenaltyPoint.objects.filter(
        organization=organization, is_excluded=False, occurred_at__gte=since
    )
    if branch is not None:
        queryset = queryset.filter(branch=branch)
    return queryset.aggregate(total=Sum("points"))["total"] or 0


# --------------------------------------------------------------------------- #
# Vendor score (A.2)
# --------------------------------------------------------------------------- #


def _excluded_booking_ids(side: str):
    return ScoreExclusion.objects.filter(side=side).values_list("booking_id", flat=True)


def collect_vendor_inputs(
    *, organization, branch=None, window_days=None
) -> formulas.VendorScoreInputs:
    config = PlatformConfig.load()
    window_days = window_days or config.score_window_days
    since = timezone.now() - timedelta(days=window_days)

    bookings = Booking.objects.filter(
        organization=organization, scheduled_start__gte=since
    ).exclude(id__in=list(_excluded_booking_ids(ScoreExclusion.Side.VENDOR)))
    if branch is not None:
        bookings = bookings.filter(branch=branch)

    # A.2.2 -- customer-caused outcomes are not vendor-eligible events.
    eligible = bookings.exclude(
        status__in=[
            BookingStatus.CANCELLED_BY_CUSTOMER,
            BookingStatus.CUSTOMER_NO_SHOW,
            BookingStatus.CANCELLED_BY_GLOWHAAT,
        ]
    )
    completed = eligible.filter(status=BookingStatus.SERVICE_COMPLETED)

    penalties = PenaltyPoint.objects.filter(
        organization=organization, is_excluded=False, occurred_at__gte=since
    )
    if branch is not None:
        penalties = penalties.filter(branch=branch)

    # A vendor-responsible late start is more than N minutes after the
    # scheduled time (A.2). Counted in Python so SQLite and PostgreSQL agree.
    late_start_count = 0
    for line in BookingService.objects.filter(booking__in=eligible, started_at__isnull=False).only(
        "started_at", "scheduled_start"
    ):
        minutes_late = (line.started_at - line.scheduled_start).total_seconds() / 60
        if minutes_late > config.vendor_late_start_minutes:
            late_start_count += 1

    complaints = Complaint.objects.filter(
        booking__in=bookings, status=ComplaintStatus.SUBSTANTIATED
    )

    invoices = CommissionInvoice.objects.filter(organization=organization, created_at__gte=since)
    severity = 0
    for invoice in invoices:
        if invoice.paid_at:
            hours = (invoice.paid_at - invoice.created_at).total_seconds() / 3600
            severity += formulas.invoice_severity_points(paid_within_hours=hours, age_days=0)
        else:
            age_days = (timezone.now() - invoice.created_at).days
            severity += formulas.invoice_severity_points(paid_within_hours=None, age_days=age_days)

    # "Process-compliant" = every line item went through OTP before start and
    # finished without an anomaly flag (20.1, EXE workflow).
    compliant = 0
    for booking in completed.prefetch_related("services"):
        lines = [
            line for line in booking.services.all() if line.status == ServiceLineStatus.FINISHED
        ]
        if lines and all(line.otp_verified_at and not line.anomaly_flagged for line in lines):
            compliant += 1

    return formulas.VendorScoreInputs(
        eligible_bookings=eligible.count(),
        completed_bookings=completed.count(),
        early_vendor_cancellations=penalties.filter(incident="early_cancellation").count(),
        late_vendor_cancellations=penalties.filter(incident="late_cancellation").count(),
        provider_no_shows=penalties.filter(incident="no_show").count(),
        vendor_caused_reschedules=bookings.filter(
            changes__change_type="rescheduled", changes__override_required=True
        )
        .distinct()
        .count(),
        late_starts=late_start_count,
        customer_attended_bookings=bookings.filter(arrived_at__isnull=False).count(),
        ordinary_complaints=complaints.filter(complaint_type="service_quality").count(),
        payment_complaints=complaints.filter(complaint_type="payment").count(),
        serious_incidents=complaints.filter(complaint_type="safety").count(),
        invoice_severity_points=severity,
        invoices_due=invoices.exclude(status=InvoiceStatus.VOID).count(),
        process_compliant_completed=compliant,
    )


@transaction.atomic
def recalculate_vendor_score(*, organization, branch=None) -> VendorScoreSnapshot:
    config = PlatformConfig.load()
    inputs = collect_vendor_inputs(organization=organization, branch=branch)
    result = formulas.vendor_score(inputs)
    today = timezone.localdate()

    snapshot = VendorScoreSnapshot.objects.create(
        organization=organization,
        branch=branch,
        score=result.score,
        band=result.band,
        components=result.components,
        inputs=inputs.__dict__,
        eligible_bookings=result.eligible_bookings,
        window_start=today - timedelta(days=config.score_window_days),
        window_end=today,
    )

    if branch is not None:
        branch.reliability_band = result.band
        branch.save(update_fields=["reliability_band", "updated_at"])
    else:
        organization.reliability_band = result.band
        organization.save(update_fields=["reliability_band", "updated_at"])

    refresh_suggestions(organization=organization, branch=branch, inputs=inputs)
    return snapshot


def recalculate_organization(*, organization) -> VendorScoreSnapshot:
    """Branch scores first, then the booking-weighted organization score (A.2)."""
    branch_results: list[tuple[int, int]] = []
    for branch in Branch.objects.filter(organization=organization):
        snapshot = recalculate_vendor_score(organization=organization, branch=branch)
        branch_results.append((snapshot.score, snapshot.eligible_bookings))

    org_snapshot = recalculate_vendor_score(organization=organization, branch=None)
    if branch_results:
        weighted = formulas.organization_score(branch_results)
        org_snapshot.score = weighted
        org_snapshot.band = formulas.vendor_band(
            weighted, sum(bookings for _s, bookings in branch_results)
        )
        org_snapshot.save(update_fields=["score", "band", "updated_at"])
        organization.reliability_band = org_snapshot.band
        organization.save(update_fields=["reliability_band", "updated_at"])
    return org_snapshot


def refresh_suggestions(*, organization, branch, inputs: formulas.VendorScoreInputs) -> None:
    """14.5 -- surface actionable advice instead of the exact score."""
    active: list[tuple[str, dict]] = []
    if inputs.late_vendor_cancellations:
        active.append(("late_cancellations", {"count": inputs.late_vendor_cancellations}))
    if inputs.provider_no_shows:
        active.append(("availability_accuracy", {"no_shows": inputs.provider_no_shows}))
    if inputs.late_starts:
        active.append(("on_time_starts", {"late_starts": inputs.late_starts}))
    if inputs.invoice_severity_points:
        active.append(("commission_overdue", {"severity": inputs.invoice_severity_points}))
    if inputs.completed_bookings and inputs.process_compliant_completed < inputs.completed_bookings:
        active.append(
            (
                "otp_workflow",
                {
                    "compliant": inputs.process_compliant_completed,
                    "completed": inputs.completed_bookings,
                },
            )
        )
    if inputs.complaint_severity_points:
        active.append(("complaints", {"severity": inputs.complaint_severity_points}))

    codes = {code for code, _evidence in active}
    ImprovementSuggestion.objects.filter(
        organization=organization, branch=branch, is_resolved=False
    ).exclude(code__in=codes).update(is_resolved=True)

    for code, evidence in active:
        ImprovementSuggestion.objects.update_or_create(
            organization=organization,
            branch=branch,
            code=code,
            defaults={
                "message": SUGGESTIONS[code],
                "evidence": evidence,
                "is_resolved": False,
            },
        )


# --------------------------------------------------------------------------- #
# Customer score (A.1) -- GlowHaat-side only
# --------------------------------------------------------------------------- #


def collect_customer_inputs(*, customer, window_days=None) -> formulas.CustomerScoreInputs:
    config = PlatformConfig.load()
    window_days = window_days or config.score_window_days
    since = timezone.now() - timedelta(days=window_days)

    bookings = Booking.objects.filter(customer=customer, scheduled_start__gte=since).exclude(
        id__in=list(_excluded_booking_ids(ScoreExclusion.Side.CUSTOMER))
    )
    cancelled = bookings.filter(status=BookingStatus.CANCELLED_BY_CUSTOMER)
    early = late = 0
    for booking in cancelled:
        if booking.cancelled_at is None:
            late += 1
            continue
        hours = (booking.scheduled_start - booking.cancelled_at).total_seconds() / 3600
        if hours >= config.advance_protection_hours:
            early += 1
        else:
            late += 1

    attended = bookings.filter(arrived_at__isnull=False)
    late_shows = 0
    for booking in attended:
        minutes = (booking.arrived_at - booking.scheduled_start).total_seconds() / 60
        if minutes > config.customer_late_show_grace_minutes:
            late_shows += 1

    return formulas.CustomerScoreInputs(
        completed_bookings=bookings.filter(status=BookingStatus.SERVICE_COMPLETED).count(),
        early_cancellations=early,
        late_cancellations=late,
        no_shows=bookings.filter(status=BookingStatus.CUSTOMER_NO_SHOW).count(),
        late_shows=late_shows,
        attended_bookings=attended.count(),
    )


@transaction.atomic
def recalculate_customer_score(*, customer):
    """Writes the GlowHaat-only snapshot and sets the vendor-visible condition.

    13.2 -- the vendor app learns only whether a 25% advance is required.
    """
    from apps.reliability.models import CustomerScoreSnapshot

    config = PlatformConfig.load()
    inputs = collect_customer_inputs(customer=customer)
    result = formulas.customer_score(inputs)
    today = timezone.localdate()

    snapshot = CustomerScoreSnapshot.objects.create(
        customer=customer,
        score=result.score,
        band=result.band,
        components=result.components,
        responsible_bookings=result.responsible_bookings,
        window_start=today - timedelta(days=config.score_window_days),
        window_end=today,
    )
    advance_required = result.band == "review_required"
    if customer.advance_payment_required != advance_required:
        customer.advance_payment_required = advance_required
        customer.save(update_fields=["advance_payment_required", "updated_at"])
    return snapshot


def excluded_from_customer_score(*, booking: Booking) -> bool:
    """13.3 -- vendor/GlowHaat-caused outcomes never hurt the customer."""
    return (
        booking.status
        in {
            BookingStatus.CANCELLED_BY_VENDOR,
            BookingStatus.CANCELLED_BY_GLOWHAAT,
            BookingStatus.PROVIDER_UNAVAILABLE,
        }
        or ScoreExclusion.objects.filter(
            Q(side=ScoreExclusion.Side.CUSTOMER), booking=booking
        ).exists()
    )
