"""Offer eligibility, custom-service approval and auto-assignment fairness."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalog import services as catalog_services
from apps.catalog.models import Offer, VendorService
from apps.common.enums import OfferType, ServiceApprovalStatus
from apps.professionals import services as professional_services
from apps.professionals.models import AssignmentDecision

pytestmark = pytest.mark.django_db


def _offer(organization, branch, service, **kwargs):
    offer = Offer.objects.create(
        organization=organization,
        name=kwargs.pop("name", "Offer"),
        offer_type=kwargs.pop("offer_type", OfferType.PERCENTAGE),
        value=kwargs.pop("value", 10),
        starts_at=kwargs.pop("starts_at", timezone.now() - timedelta(hours=1)),
        **kwargs,
    )
    offer.services.add(service)
    offer.branches.add(branch)
    return offer


def test_custom_service_is_not_publishable_until_approved(organization):
    service = VendorService.objects.create(
        organization=organization,
        name="Signature glow ritual",
        base_price=2500,
        expected_duration_minutes=90,
        approval_status=ServiceApprovalStatus.PENDING_APPROVAL,
    )
    assert service.is_custom is True
    assert service.is_publishable is False

    service.approval_status = ServiceApprovalStatus.APPROVED
    service.save()
    assert service.is_publishable is True

    service.approval_status = ServiceApprovalStatus.SUSPENDED
    service.save()
    assert service.is_publishable is False


def test_professional_price_beats_branch_price(organization, branch, vendor_service, professional):
    from apps.catalog.models import ServicePriceOverride

    ServicePriceOverride.objects.create(
        vendor_service=vendor_service, branch=branch, price=Decimal("900")
    )
    ServicePriceOverride.objects.create(
        vendor_service=vendor_service,
        branch=branch,
        professional=professional,
        price=Decimal("1500"),
        duration_minutes=75,
    )
    assert vendor_service.price_for(branch=branch) == Decimal("900.00")
    assert vendor_service.price_for(branch=branch, professional=professional) == Decimal("1500.00")
    assert vendor_service.duration_for(branch=branch, professional=professional) == 75
    assert vendor_service.duration_for(branch=branch) == 60


def test_percentage_and_fixed_offers_are_ranked_by_savings(organization, branch, vendor_service):
    _offer(organization, branch, vendor_service, name="10%", value=10)
    _offer(
        organization,
        branch,
        vendor_service,
        name="Flat 200",
        offer_type=OfferType.FIXED,
        value=200,
    )
    quotes = catalog_services.eligible_offers(
        organization=organization,
        branch=branch,
        service_ids=[vendor_service.id],
        booking_value=Decimal("1000"),
    )
    assert [quote.offer.name for quote in quotes] == ["Flat 200", "10%"]
    best = catalog_services.recommend_offer(quotes)
    assert best.discount == Decimal("200.00")
    assert best.final_amount == Decimal("800.00")


def test_percentage_offer_respects_its_cap(organization, branch, vendor_service):
    _offer(
        organization,
        branch,
        vendor_service,
        value=50,
        max_discount_amount=Decimal("100"),
    )
    quotes = catalog_services.eligible_offers(
        organization=organization,
        branch=branch,
        service_ids=[vendor_service.id],
        booking_value=Decimal("1000"),
    )
    assert quotes[0].discount == Decimal("100.00")


def test_expired_suspended_and_future_offers_are_excluded(organization, branch, vendor_service):
    _offer(
        organization,
        branch,
        vendor_service,
        name="expired",
        ends_at=timezone.now() - timedelta(minutes=1),
    )
    _offer(
        organization,
        branch,
        vendor_service,
        name="future",
        starts_at=timezone.now() + timedelta(days=1),
    )
    suspended = _offer(organization, branch, vendor_service, name="suspended")
    suspended.suspended_by_glowhaat = True
    suspended.save()

    quotes = catalog_services.eligible_offers(
        organization=organization,
        branch=branch,
        service_ids=[vendor_service.id],
        booking_value=Decimal("1000"),
    )
    assert quotes == []


def test_minimum_booking_value_is_enforced(organization, branch, vendor_service):
    _offer(organization, branch, vendor_service, min_booking_value=Decimal("2000"))
    assert (
        catalog_services.eligible_offers(
            organization=organization,
            branch=branch,
            service_ids=[vendor_service.id],
            booking_value=Decimal("1000"),
        )
        == []
    )


def _record_completions(organization, branch, vendor_service, professional, count, phone):
    from apps.bookings.models import Booking, BookingService, Customer
    from apps.common.enums import BookingStatus, ServiceLineStatus

    customer = Customer.objects.create(full_name="Hist", phone=phone)
    when = timezone.now() - timedelta(days=3)
    booking = Booking.objects.create(
        organization=organization,
        branch=branch,
        customer=customer,
        status=BookingStatus.SERVICE_COMPLETED,
        scheduled_start=when,
        scheduled_end=when + timedelta(minutes=60),
    )
    for _ in range(count):
        BookingService.objects.create(
            booking=booking,
            vendor_service=vendor_service,
            professional=professional,
            scheduled_start=when,
            scheduled_end=when + timedelta(minutes=60),
            expected_duration_minutes=60,
            price=Decimal("1000"),
            status=ServiceLineStatus.FINISHED,
            finished_at=when,
        )


def test_pool_classification_uses_the_five_booking_threshold(
    organization, branch, vendor_service, professional, professional_two
):
    _record_completions(organization, branch, vendor_service, professional, 6, "01700000009")
    _record_completions(organization, branch, vendor_service, professional_two, 2, "01700000011")

    stats = professional_services.collect_stats([professional, professional_two], vendor_service)
    by_name = {entry.professional.display_name: entry for entry in stats}
    assert by_name["Pro One"].completed_count == 6
    assert by_name["Pro One"].pool == "established"
    assert by_name["Pro Two"].completed_count == 2
    assert by_name["Pro Two"].pool == "new"  # fewer than five for this service


def test_established_pool_is_ranked_by_fewer_completions(
    organization, branch, vendor_service, professional, professional_two
):
    _record_completions(organization, branch, vendor_service, professional, 6, "01700000012")
    _record_completions(organization, branch, vendor_service, professional_two, 9, "01700000013")
    stats = professional_services.collect_stats([professional, professional_two], vendor_service)
    assert {entry.pool for entry in stats} == {"established"}
    ranked = professional_services.rank_candidates(stats)
    assert ranked[0].professional == professional  # 6 completions beats 9


def test_new_professional_pool_receives_roughly_the_configured_share(
    organization, branch, vendor_service, professional, professional_two
):
    """8.2 -- about 20% of eligible automatic assignments go to the new pool."""
    _record_completions(organization, branch, vendor_service, professional, 6, "01700000014")
    stats = professional_services.collect_stats([professional, professional_two], vendor_service)
    runs = 400
    new_first = sum(
        1
        for _ in range(runs)
        if professional_services.rank_candidates(stats)[0].professional == professional_two
    )
    share = new_first / runs
    assert 0.08 < share < 0.35  # ~0.20 with sampling slack


def test_consecutive_system_assignments_are_capped(
    organization, branch, vendor_service, professional, professional_two, slot
):
    from apps.bookings.models import Booking, BookingService, Customer
    from apps.common.enums import BookingStatus

    customer = Customer.objects.create(full_name="Streak", phone="01700000010")
    booking = Booking.objects.create(
        organization=organization,
        branch=branch,
        customer=customer,
        status=BookingStatus.CONFIRMED,
        scheduled_start=slot,
        scheduled_end=slot + timedelta(minutes=60),
    )
    for _ in range(2):
        line = BookingService.objects.create(
            booking=booking,
            vendor_service=vendor_service,
            professional=professional,
            scheduled_start=slot - timedelta(days=1),
            scheduled_end=slot - timedelta(days=1) + timedelta(minutes=60),
            expected_duration_minutes=60,
            price=Decimal("1000"),
        )
        AssignmentDecision.objects.create(
            booking_service=line,
            professional=professional,
            method=AssignmentDecision.Method.SYSTEM,
        )

    chosen, considered = professional_services.auto_assign(
        branch=branch,
        vendor_service=vendor_service,
        start=slot + timedelta(hours=5),
        duration_minutes=60,
    )
    assert chosen == professional_two
    assert considered


def test_availability_respects_leave_and_blocked_periods(professional, slot):
    from apps.professionals.models import AvailabilityException, BlockedPeriod

    end = slot + timedelta(minutes=60)
    assert professional_services.is_free(professional, slot, end) is True

    block = BlockedPeriod.objects.create(
        professional=professional, starts_at=slot, ends_at=end, reason="training"
    )
    assert professional_services.is_free(professional, slot, end) is False
    block.delete()

    AvailabilityException.objects.create(
        professional=professional, date=timezone.localtime(slot).date(), is_available=False
    )
    assert professional_services.is_free(professional, slot, end) is False


def test_service_outside_working_hours_is_not_bookable(professional, slot):
    # Availability is 09:00-21:00, so a 23:00 start cannot fit.
    late = slot.replace(hour=23, minute=0)
    assert professional_services.is_free(professional, late, late + timedelta(minutes=60)) is False
