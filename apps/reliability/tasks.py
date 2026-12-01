"""Nightly reliability recalculation (rolling 90-day window)."""

from __future__ import annotations

from celery import shared_task

from apps.bookings.models import Customer
from apps.common.enums import OnboardingStatus
from apps.organizations.models import VendorOrganization
from apps.reliability import services


@shared_task
def recalculate_all_vendor_scores() -> dict[str, int]:
    count = 0
    for organization in VendorOrganization.objects.filter(
        onboarding_status__in=[OnboardingStatus.ACTIVATED, OnboardingStatus.APPROVED]
    ):
        services.recalculate_organization(organization=organization)
        count += 1
    return {"organizations": count}


@shared_task
def recalculate_customer_scores(limit: int = 500) -> dict[str, int]:
    """GlowHaat-side job; vendors only ever see the resulting payment condition."""
    count = 0
    for customer in Customer.objects.filter(bookings__isnull=False).distinct()[:limit]:
        services.recalculate_customer_score(customer=customer)
        count += 1
    return {"customers": count}
