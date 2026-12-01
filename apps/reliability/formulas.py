"""Appendix A formulas, as pure functions.

Kept free of Django so they can be unit-tested directly against the worked
rules in the handover document. Both scores use a rolling 90-day window and a
confidence shrink toward 70 for thin history.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.common.enums import ReliabilityBand

CUSTOMER_WEIGHTS = {
    "completion": 45,
    "show_up": 30,
    "cancellation_discipline": 15,
    "punctuality": 10,
}

VENDOR_WEIGHTS = {
    "booking_fulfilment": 30,
    "cancellation_discipline": 20,
    "service_start_punctuality": 15,
    "complaint_incident": 15,
    "commission_compliance": 10,
    "process_integrity": 10,
}

#: A.2.1 commission invoice severity points.
INVOICE_SEVERITY = {
    "within_72h": 0,
    "within_7d": 1,
    "within_14d": 3,
    "unpaid_14d": 5,
}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _adjusted_raw(components: dict[str, float | None], weights: dict[str, int]) -> float | None:
    """Sum of available weighted scores / sum of available weights."""
    weighted = 0.0
    total_weight = 0
    for name, score in components.items():
        if score is None:
            continue
        weighted += score * weights[name]
        total_weight += weights[name]
    if total_weight == 0:
        return None
    return weighted / total_weight


@dataclass(frozen=True)
class CustomerScoreInputs:
    completed_bookings: int = 0
    early_cancellations: int = 0
    late_cancellations: int = 0
    no_shows: int = 0
    late_shows: int = 0
    attended_bookings: int = 0

    @property
    def responsible_bookings(self) -> int:
        return (
            self.completed_bookings
            + self.early_cancellations
            + self.late_cancellations
            + self.no_shows
        )


@dataclass(frozen=True)
class CustomerScore:
    score: int
    band: str
    components: dict[str, float | None]
    responsible_bookings: int


def customer_components(inputs: CustomerScoreInputs) -> dict[str, float | None]:
    total = inputs.responsible_bookings
    if total == 0:
        return dict.fromkeys(CUSTOMER_WEIGHTS, None)

    completion = inputs.completed_bookings / total * 100
    show_up = _clamp(100 * (1 - (2 * inputs.no_shows) / total))
    discipline = _clamp(
        100 * (1 - ((0.25 * inputs.early_cancellations) + inputs.late_cancellations) / total)
    )
    punctuality = (
        _clamp(100 * (1 - (1.5 * inputs.late_shows) / inputs.attended_bookings))
        if inputs.attended_bookings
        else None
    )
    return {
        "completion": completion,
        "show_up": show_up,
        "cancellation_discipline": discipline,
        "punctuality": punctuality,
    }


def customer_band(score: int, responsible_bookings: int) -> str:
    """13.1 classification, including the limited-history cases."""
    if responsible_bookings == 0:
        return ReliabilityBand.LIMITED_HISTORY
    if responsible_bookings <= 2:
        return ReliabilityBand.LIMITED_HISTORY
    if score >= 90:
        return ReliabilityBand.EXCELLENT
    if score >= 80:
        return ReliabilityBand.RELIABLE
    if score >= 70:
        return ReliabilityBand.MODERATE
    if score >= 55:
        return ReliabilityBand.HIGHER_RISK
    return ReliabilityBand.REVIEW_REQUIRED


def customer_score(inputs: CustomerScoreInputs) -> CustomerScore:
    components = customer_components(inputs)
    raw = _adjusted_raw(components, CUSTOMER_WEIGHTS)
    total = inputs.responsible_bookings
    if raw is None:
        score = 70
    else:
        shrink = total / (total + 5)
        score = round(_clamp(70 + shrink * (raw - 70)))
    return CustomerScore(
        score=int(score),
        band=customer_band(int(score), total),
        components=components,
        responsible_bookings=total,
    )


@dataclass(frozen=True)
class VendorScoreInputs:
    eligible_bookings: int = 0
    completed_bookings: int = 0
    early_vendor_cancellations: int = 0
    late_vendor_cancellations: int = 0
    provider_no_shows: int = 0
    vendor_caused_reschedules: int = 0
    late_starts: int = 0
    customer_attended_bookings: int = 0
    ordinary_complaints: int = 0
    payment_complaints: int = 0
    serious_incidents: int = 0
    invoice_severity_points: int = 0
    invoices_due: int = 0
    process_compliant_completed: int = 0

    @property
    def weighted_incident_points(self) -> int:
        return (
            self.early_vendor_cancellations
            + 3 * self.late_vendor_cancellations
            + 5 * self.provider_no_shows
            + 2 * self.vendor_caused_reschedules
        )

    @property
    def complaint_severity_points(self) -> int:
        return (
            2 * self.ordinary_complaints + 3 * self.payment_complaints + 5 * self.serious_incidents
        )


@dataclass(frozen=True)
class VendorScore:
    score: int
    band: str
    components: dict[str, float | None]
    eligible_bookings: int


def vendor_components(inputs: VendorScoreInputs) -> dict[str, float | None]:
    eligible = inputs.eligible_bookings
    completed = inputs.completed_bookings

    fulfilment = (completed / eligible * 100) if eligible else None
    discipline = (
        _clamp(100 * (1 - inputs.weighted_incident_points / (5 * eligible))) if eligible else None
    )
    punctuality = (
        _clamp(100 * (1 - (1.5 * inputs.late_starts) / inputs.customer_attended_bookings))
        if inputs.customer_attended_bookings
        else None
    )
    complaints = (
        _clamp(100 * (1 - inputs.complaint_severity_points / (5 * completed)))
        if completed
        else None
    )
    commission = (
        _clamp(100 * (1 - inputs.invoice_severity_points / (5 * inputs.invoices_due)))
        if inputs.invoices_due
        else None
    )
    process = (inputs.process_compliant_completed / completed * 100) if completed else None

    return {
        "booking_fulfilment": fulfilment,
        "cancellation_discipline": discipline,
        "service_start_punctuality": punctuality,
        "complaint_incident": complaints,
        "commission_compliance": commission,
        "process_integrity": process,
    }


def vendor_band(score: int, eligible_bookings: int, minimum_history: int = 3) -> str:
    """14.3 bands; thin history is reported as 'new vendor'."""
    if eligible_bookings < minimum_history:
        return ReliabilityBand.LIMITED_HISTORY
    if score >= 90:
        return ReliabilityBand.EXCELLENT
    if score >= 80:
        return ReliabilityBand.RELIABLE
    if score >= 70:
        return ReliabilityBand.MODERATE
    if score >= 55:
        return ReliabilityBand.HIGHER_RISK
    return ReliabilityBand.REVIEW_REQUIRED


def vendor_score(inputs: VendorScoreInputs) -> VendorScore:
    components = vendor_components(inputs)
    raw = _adjusted_raw(components, VENDOR_WEIGHTS)
    eligible = inputs.eligible_bookings
    if raw is None:
        score = 70  # new vendors start at 70 (A.2)
    else:
        shrink = eligible / (eligible + 20)
        score = round(_clamp(70 + shrink * (raw - 70)))
    return VendorScore(
        score=int(score),
        band=vendor_band(int(score), eligible),
        components=components,
        eligible_bookings=eligible,
    )


def organization_score(branch_scores: list[tuple[int, int]]) -> int:
    """A.2 -- branch scores weighted by each branch's eligible bookings."""
    total_bookings = sum(bookings for _score, bookings in branch_scores)
    if total_bookings == 0:
        return 70
    weighted = sum(score * bookings for score, bookings in branch_scores)
    return int(round(weighted / total_bookings))


def invoice_severity_points(*, paid_within_hours: float | None, age_days: float) -> int:
    """A.2.1 -- severity of one commission invoice outcome."""
    if paid_within_hours is not None:
        if paid_within_hours <= 72:
            return INVOICE_SEVERITY["within_72h"]
        if paid_within_hours <= 7 * 24:
            return INVOICE_SEVERITY["within_7d"]
        if paid_within_hours <= 14 * 24:
            return INVOICE_SEVERITY["within_14d"]
        return INVOICE_SEVERITY["unpaid_14d"]
    return (
        INVOICE_SEVERITY["unpaid_14d"]
        if age_days > 14
        else (
            INVOICE_SEVERITY["within_14d"]
            if age_days > 7
            else INVOICE_SEVERITY["within_7d"] if age_days > 3 else INVOICE_SEVERITY["within_72h"]
        )
    )
