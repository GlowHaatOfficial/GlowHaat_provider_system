"""Scheduled money jobs (commission ageing, end-of-day invoices, T+1 settlements)."""

from __future__ import annotations

from datetime import date

from celery import shared_task
from django.utils import timezone

from apps.common.enums import InvoiceStatus, OnboardingStatus
from apps.organizations.models import VendorOrganization
from apps.payments import services
from apps.payments.models import CommissionInvoice


@shared_task
def issue_end_of_day_commission_invoices(day: str | None = None) -> dict[str, int]:
    """FIN-02 -- one invoice per activated organization with direct payments."""
    target = date.fromisoformat(day) if day else timezone.localdate()
    issued = 0
    for organization in VendorOrganization.objects.filter(
        onboarding_status=OnboardingStatus.ACTIVATED
    ):
        if services.issue_commission_invoice(organization=organization, day=target) is not None:
            issued += 1
    return {"issued": issued, "day": str(target)}


@shared_task
def age_commission_invoices() -> dict[str, int]:
    """FIN-04/FIN-05 -- walk unpaid invoices through warning, fee and restriction."""
    unpaid = CommissionInvoice.objects.exclude(status__in=[InvoiceStatus.PAID, InvoiceStatus.VOID])
    for invoice in unpaid.select_related("organization"):
        services.age_invoice(invoice=invoice)
    return {"processed": unpaid.count()}


@shared_task
def create_daily_settlements(day: str | None = None) -> dict[str, int]:
    """12.4 -- T+1 settlement of GlowHaat-collected money."""
    target = date.fromisoformat(day) if day else timezone.localdate()
    created = 0
    for organization in VendorOrganization.objects.filter(
        onboarding_status=OnboardingStatus.ACTIVATED
    ):
        if services.create_settlement(organization=organization, day=target) is not None:
            created += 1
    return {"created": created, "day": str(target)}
