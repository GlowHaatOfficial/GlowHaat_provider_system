"""Offer eligibility and discount calculation (handover doc 7.2).

CAT-09: a booking never carries two discounts. CAT-10: the system may recommend
the best offer, but the customer picks. CAT-11: eligibility is recalculated
whenever service, branch, professional, date, time or booking value changes --
which is why this module takes the booking state as arguments and holds no
state of its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import Offer
from apps.common.enums import OfferType
from apps.common.utils import money


@dataclass(frozen=True)
class OfferQuote:
    offer: Offer
    discount: Decimal
    final_amount: Decimal

    @property
    def savings(self) -> Decimal:
        return self.discount

    @property
    def offer_id(self):
        return self.offer.id


def compute_discount(offer: Offer, *, booking_value: Decimal) -> Decimal:
    booking_value = Decimal(booking_value)
    if offer.offer_type == OfferType.FIXED:
        discount = Decimal(offer.value)
    elif offer.offer_type == OfferType.PERCENTAGE:
        discount = booking_value * Decimal(offer.value) / Decimal(100)
    elif offer.offer_type in {OfferType.PACKAGE, OfferType.BUNDLE}:
        # value is the all-in package price.
        discount = max(booking_value - Decimal(offer.value), Decimal(0))
    else:  # pragma: no cover - defensive
        discount = Decimal(0)

    if offer.max_discount_amount is not None:
        discount = min(discount, Decimal(offer.max_discount_amount))
    return money(min(max(discount, Decimal(0)), booking_value))


def eligible_offers(
    *, organization, branch, service_ids, booking_value: Decimal, when=None
) -> list[OfferQuote]:
    """Every live offer that covers all requested services for this branch."""
    when = when or timezone.now()
    service_ids = {str(sid) for sid in service_ids}

    candidates = (
        Offer.objects.filter(organization=organization, is_active=True, suspended_by_glowhaat=False)
        .filter(starts_at__lte=when)
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=when))
        .prefetch_related("services", "branches")
    )

    quotes: list[OfferQuote] = []
    for offer in candidates:
        if offer.min_booking_value and Decimal(booking_value) < Decimal(offer.min_booking_value):
            continue
        offer_branches = {str(b.id) for b in offer.branches.all()}
        if offer_branches and branch is not None and str(branch.id) not in offer_branches:
            continue
        offer_services = {str(s.id) for s in offer.services.all()}
        if offer_services:
            if offer.offer_type in {OfferType.PACKAGE, OfferType.BUNDLE}:
                # A package applies only when every packaged service is booked.
                if not offer_services.issubset(service_ids):
                    continue
            elif not offer_services & service_ids:
                continue
        discount = compute_discount(offer, booking_value=booking_value)
        if discount <= 0:
            continue
        quotes.append(
            OfferQuote(
                offer=offer,
                discount=discount,
                final_amount=money(Decimal(booking_value) - discount),
            )
        )

    return sorted(quotes, key=lambda quote: quote.discount, reverse=True)


def recommend_offer(quotes: list[OfferQuote]) -> OfferQuote | None:
    """CAT-10 -- highest savings is only a recommendation; the customer selects."""
    return quotes[0] if quotes else None
