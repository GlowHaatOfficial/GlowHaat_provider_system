"""Appendix A formula checks (no database needed)."""

from __future__ import annotations

from apps.common.enums import ReliabilityBand
from apps.reliability import formulas as f


def test_customer_score_perfect_history_is_pulled_toward_70_when_thin():
    """Final Score = 70 + (N/(N+5)) x (raw - 70): 3 perfect bookings cannot hit 100."""
    inputs = f.CustomerScoreInputs(completed_bookings=3, attended_bookings=3)
    result = f.customer_score(inputs)
    assert result.responsible_bookings == 3
    # raw = 100, shrink = 3/8 -> 70 + 0.375 * 30 = 81.25 -> 81
    assert result.score == 81
    assert result.band == ReliabilityBand.RELIABLE


def test_customer_score_with_no_history_starts_at_70_and_limited_band():
    result = f.customer_score(f.CustomerScoreInputs())
    assert result.score == 70
    assert result.band == ReliabilityBand.LIMITED_HISTORY


def test_customer_no_shows_hurt_twice_as_much_as_a_cancellation():
    with_no_show = f.customer_score(
        f.CustomerScoreInputs(completed_bookings=9, no_shows=1, attended_bookings=9)
    )
    with_late_cancel = f.customer_score(
        f.CustomerScoreInputs(completed_bookings=9, late_cancellations=1, attended_bookings=9)
    )
    assert with_no_show.score < with_late_cancel.score


def test_customer_punctuality_component_is_dropped_when_nothing_attended():
    components = f.customer_components(
        f.CustomerScoreInputs(completed_bookings=0, late_cancellations=2)
    )
    assert components["punctuality"] is None
    # The missing weight is renormalised rather than scored as zero.
    assert f._adjusted_raw(components, f.CUSTOMER_WEIGHTS) is not None


def test_vendor_new_vendor_starts_at_70_with_limited_history():
    result = f.vendor_score(f.VendorScoreInputs())
    assert result.score == 70
    assert result.band == ReliabilityBand.LIMITED_HISTORY


def test_vendor_weighted_incident_points_follow_the_table():
    inputs = f.VendorScoreInputs(
        early_vendor_cancellations=1,
        late_vendor_cancellations=1,
        provider_no_shows=1,
        vendor_caused_reschedules=1,
    )
    assert inputs.weighted_incident_points == 1 + 3 + 5 + 2


def test_vendor_complaint_severity_points_follow_the_table():
    inputs = f.VendorScoreInputs(ordinary_complaints=1, payment_complaints=1, serious_incidents=1)
    assert inputs.complaint_severity_points == 2 + 3 + 5


def test_vendor_clean_operator_with_long_history_scores_high():
    inputs = f.VendorScoreInputs(
        eligible_bookings=200,
        completed_bookings=200,
        customer_attended_bookings=200,
        invoices_due=10,
        process_compliant_completed=200,
    )
    result = f.vendor_score(inputs)
    assert result.score >= 90
    assert result.band == ReliabilityBand.EXCELLENT


def test_vendor_no_show_heavy_operator_drops_into_a_lower_band():
    inputs = f.VendorScoreInputs(
        eligible_bookings=40,
        completed_bookings=20,
        provider_no_shows=15,
        customer_attended_bookings=20,
        late_starts=10,
        invoices_due=4,
        invoice_severity_points=12,
        process_compliant_completed=10,
    )
    result = f.vendor_score(inputs)
    assert result.score < 70
    assert result.band in {
        ReliabilityBand.HIGHER_RISK,
        ReliabilityBand.REVIEW_REQUIRED,
        ReliabilityBand.MODERATE,
    }


def test_organization_score_is_weighted_by_eligible_bookings():
    # 90 over 100 bookings and 50 over 10 bookings -> much closer to 90.
    assert f.organization_score([(90, 100), (50, 10)]) == 86


def test_invoice_severity_matches_a_2_1():
    assert f.invoice_severity_points(paid_within_hours=10, age_days=0) == 0
    assert f.invoice_severity_points(paid_within_hours=100, age_days=0) == 1
    assert f.invoice_severity_points(paid_within_hours=200, age_days=0) == 3
    assert f.invoice_severity_points(paid_within_hours=400, age_days=0) == 5
    assert f.invoice_severity_points(paid_within_hours=None, age_days=20) == 5
