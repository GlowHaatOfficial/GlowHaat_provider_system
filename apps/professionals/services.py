"""Availability maths and the auto-assignment rule (handover doc 8).

Capacity is derived purely from *qualified professional availability* and the
expected service duration -- there is no room/chair/equipment model (PRO-07).
GlowHaat bookings and off-platform appointments share one calendar (9.1), so
both are counted here through ``bookings.BookingService``.

ASSUMPTION flagged for product confirmation: 8.2 says the established pool is
ranked by "completed count for the same service within the previous 90 days"
without stating the direction. Fairness-aware allocation only makes sense if
*fewer* completed bookings rank higher, so that is what this implements.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.apps import apps
from django.db.models import Q
from django.utils import timezone

from apps.common.enums import BLOCKING_BOOKING_STATUSES, ServiceLineStatus
from apps.common.models import PlatformConfig
from apps.common.utils import overlaps
from apps.professionals.models import (
    AvailabilityException,
    AvailabilityRule,
    BlockedPeriod,
    Professional,
)

Window = tuple[datetime, datetime]


def _aware(day: date, moment: time) -> datetime:
    return timezone.make_aware(datetime.combine(day, moment), timezone.get_current_timezone())


def _subtract(windows: list[Window], start: datetime, end: datetime) -> list[Window]:
    result: list[Window] = []
    for window_start, window_end in windows:
        if not overlaps(window_start, window_end, start, end):
            result.append((window_start, window_end))
            continue
        if window_start < start:
            result.append((window_start, start))
        if end < window_end:
            result.append((end, window_end))
    return result


def availability_windows(professional: Professional, day: date) -> list[Window]:
    """Bookable windows for one professional on one calendar day."""
    rules = (
        AvailabilityRule.objects.filter(
            professional=professional, weekday=day.weekday(), is_active=True
        )
        .filter(Q(effective_from__isnull=True) | Q(effective_from__lte=day))
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day))
    )
    windows: list[Window] = [
        (_aware(day, rule.start_time), _aware(day, rule.end_time)) for rule in rules
    ]

    exceptions = AvailabilityException.objects.filter(professional=professional, date=day)
    for exception in exceptions:
        if exception.is_available:
            start = _aware(day, exception.start_time or time.min)
            end = (
                _aware(day, exception.end_time)
                if exception.end_time
                else _aware(day, time.max.replace(microsecond=0))
            )
            windows.append((start, end))
        else:
            if exception.start_time and exception.end_time:
                windows = _subtract(
                    windows, _aware(day, exception.start_time), _aware(day, exception.end_time)
                )
            else:
                windows = []  # full-day leave
                break

    windows.sort()
    return windows


def within_availability(professional: Professional, start: datetime, end: datetime) -> bool:
    """True when [start, end) fits inside one availability window (PRO-05)."""
    local_start = timezone.localtime(start)
    local_end = timezone.localtime(end)
    days = {local_start.date(), local_end.date()}
    for day in sorted(days):
        for window_start, window_end in availability_windows(professional, day):
            if window_start <= start and end <= window_end:
                return True
    return False


def has_conflict(
    professional: Professional,
    start: datetime,
    end: datetime,
    *,
    exclude_booking_service_id=None,
) -> bool:
    """CAL-04 -- overlapping assignments and blocked periods are never allowed."""
    if BlockedPeriod.objects.filter(
        professional=professional, starts_at__lt=end, ends_at__gt=start
    ).exists():
        return True

    BookingService = apps.get_model("bookings", "BookingService")
    clashes = BookingService.objects.filter(
        professional=professional,
        scheduled_start__lt=end,
        scheduled_end__gt=start,
        booking__status__in=list(BLOCKING_BOOKING_STATUSES),
    ).exclude(status=ServiceLineStatus.CANCELLED)
    if exclude_booking_service_id:
        clashes = clashes.exclude(id=exclude_booking_service_id)
    return clashes.exists()


def is_free(
    professional: Professional,
    start: datetime,
    end: datetime,
    *,
    exclude_booking_service_id=None,
) -> bool:
    if not professional.is_active:
        return False
    if not within_availability(professional, start, end):
        return False
    return not has_conflict(
        professional, start, end, exclude_booking_service_id=exclude_booking_service_id
    )


def available_professionals(
    *, branch, vendor_service, start: datetime, duration_minutes: int, exclude_ids=()
) -> list[Professional]:
    """Qualified professionals free for the full expected duration (PRO-04)."""
    end = start + timedelta(minutes=duration_minutes)
    candidates = (
        Professional.objects.filter(
            branch=branch,
            is_active=True,
            professional_services__vendor_service=vendor_service,
            professional_services__is_qualified=True,
        )
        .exclude(id__in=list(exclude_ids))
        .distinct()
    )
    return [professional for professional in candidates if is_free(professional, start, end)]


# --------------------------------------------------------------------------- #
# Auto-assignment (8.2)
# --------------------------------------------------------------------------- #


@dataclass
class CandidateStats:
    professional: Professional
    completed_count: int = 0
    rating: float = 0.0
    last_system_assignment: datetime | None = None
    consecutive_system: int = 0
    pool: str = "established"
    considered: dict = field(default_factory=dict)


def _completed_count(professional, vendor_service, since) -> int:
    BookingService = apps.get_model("bookings", "BookingService")
    return BookingService.objects.filter(
        professional=professional,
        vendor_service=vendor_service,
        status=ServiceLineStatus.FINISHED,
        finished_at__gte=since,
    ).count()


def _service_rating(professional, vendor_service) -> float:
    link = professional.professional_services.filter(vendor_service=vendor_service).first()
    return float(link.rating_average) if link else 0.0


def _last_system_assignment(professional) -> datetime | None:
    AssignmentDecision = apps.get_model("professionals", "AssignmentDecision")
    decision = (
        AssignmentDecision.objects.filter(professional=professional, method="system")
        .order_by("-created_at")
        .first()
    )
    return decision.created_at if decision else None


def _consecutive_system_assignments(professional, vendor_service, limit: int) -> int:
    """How many of the most recent system assignments for this service went here."""
    AssignmentDecision = apps.get_model("professionals", "AssignmentDecision")
    recent = (
        AssignmentDecision.objects.filter(
            method="system", booking_service__vendor_service=vendor_service
        )
        .order_by("-created_at")
        .values_list("professional_id", flat=True)[: limit + 1]
    )
    streak = 0
    for professional_id in recent:
        if professional_id == professional.id:
            streak += 1
        else:
            break
    return streak


def collect_stats(candidates, vendor_service, config=None) -> list[CandidateStats]:
    config = config or PlatformConfig.load()
    since = timezone.now() - timedelta(days=config.assignment_window_days)
    limit = config.max_consecutive_system_assignments

    stats: list[CandidateStats] = []
    for professional in candidates:
        completed = _completed_count(professional, vendor_service, since)
        entry = CandidateStats(
            professional=professional,
            completed_count=completed,
            rating=_service_rating(professional, vendor_service),
            last_system_assignment=_last_system_assignment(professional),
            consecutive_system=_consecutive_system_assignments(professional, vendor_service, limit),
            pool=(
                "new" if completed < config.new_professional_booking_threshold else "established"
            ),
        )
        entry.considered = {
            "professional": str(professional.id),
            "completed_90d": completed,
            "rating": entry.rating,
            "pool": entry.pool,
            "consecutive_system": entry.consecutive_system,
        }
        stats.append(entry)
    return stats


def _sort_key(entry: CandidateStats):
    # Fewer completed first (fairness), then higher rating, then the one that has
    # waited longest since its last system assignment, then random.
    never_assigned = entry.last_system_assignment is None
    waited = 0.0 if never_assigned else -entry.last_system_assignment.timestamp()
    return (
        entry.completed_count,
        -entry.rating,
        0 if never_assigned else 1,
        waited,
        random.random(),
    )


def rank_candidates(stats: list[CandidateStats], config=None) -> list[CandidateStats]:
    config = config or PlatformConfig.load()
    limit = config.max_consecutive_system_assignments

    allowed = [entry for entry in stats if entry.consecutive_system < limit]
    if not allowed:
        # Consecutive limit only applies "when alternatives are available".
        allowed = list(stats)

    established = sorted((entry for entry in allowed if entry.pool == "established"), key=_sort_key)
    new_pool = sorted((entry for entry in allowed if entry.pool == "new"), key=_sort_key)

    allocation = float(config.new_professional_allocation_percent) / 100.0
    prefer_new = bool(new_pool) and (not established or random.random() < allocation)
    return (new_pool + established) if prefer_new else (established + new_pool)


def auto_assign(
    *, branch, vendor_service, start: datetime, duration_minutes: int, exclude_ids=()
) -> tuple[Professional | None, list[dict]]:
    """Pick a professional by the approved fairness-aware rule.

    Returns the chosen professional (or None) plus the considered set, which the
    caller stores on an ``AssignmentDecision`` for auditability.
    """
    candidates = available_professionals(
        branch=branch,
        vendor_service=vendor_service,
        start=start,
        duration_minutes=duration_minutes,
        exclude_ids=exclude_ids,
    )
    if not candidates:
        return None, []

    config = PlatformConfig.load()
    stats = collect_stats(candidates, vendor_service, config)
    ranked = rank_candidates(stats, config)
    considered = [entry.considered for entry in ranked]
    return (ranked[0].professional if ranked else None), considered
