from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.audit import services as audit
from apps.catalog import serializers as s
from apps.catalog import services
from apps.catalog.models import (
    MasterService,
    MasterServiceCategory,
    Offer,
    ServicePriceOverride,
    VendorService,
)
from apps.common import capabilities as caps
from apps.common.enums import ServiceApprovalStatus
from apps.common.permissions import HasCapability, IsVendorUser
from apps.common.scoping import ScopedQuerysetMixin, resolve_scope


class MasterCategoryViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_classes = [IsVendorUser]
    serializer_class = s.MasterServiceCategorySerializer
    queryset = MasterServiceCategory.objects.filter(is_active=True)
    pagination_class = None


class MasterServiceViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """CAT-01 -- the approved GlowHaat master catalogue, read-only for vendors."""

    permission_classes = [IsVendorUser]
    serializer_class = s.MasterServiceSerializer
    queryset = MasterService.objects.select_related("category").filter(is_active=True)
    filterset_fields = ("category",)
    search_fields = ("name", "name_bn")


class VendorServiceViewSet(ScopedQuerysetMixin, viewsets.ModelViewSet):
    permission_classes = [HasCapability]
    capability_map = {"unsafe": caps.MANAGE_SERVICES}
    serializer_class = s.VendorServiceSerializer
    queryset = (
        VendorService.objects.select_related("master_service")
        .prefetch_related("branches", "price_overrides")
        .all()
    )
    branch_lookup = None
    filterset_fields = ("is_active", "approval_status", "branches")
    search_fields = ("name", "name_bn")

    def get_queryset(self):
        queryset = super().get_queryset()
        scope = self.scope
        if scope.branch is not None:
            queryset = queryset.filter(branches=scope.branch)
        return queryset.distinct()

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        # CAT-02 -- a custom service starts unpublished, pending GlowHaat approval.
        status_value = (
            ServiceApprovalStatus.MASTER
            if serializer.validated_data.get("master_service")
            else ServiceApprovalStatus.PENDING_APPROVAL
        )
        service = serializer.save(organization=scope.organization, approval_status=status_value)
        audit.record_from_scope(
            scope,
            action="service.created",
            obj=service,
            new_value={
                "name": service.name,
                "price": str(service.base_price),
                "duration": service.expected_duration_minutes,
                "approval_status": service.approval_status,
            },
        )

    def perform_update(self, serializer):
        scope = resolve_scope(self.request)
        previous = {
            "price": str(serializer.instance.base_price),
            "duration": serializer.instance.expected_duration_minutes,
        }
        service = serializer.save()
        # CAT-03 -- operational edits to an approved custom service need no
        # reapproval. Historical bookings keep their booked duration (22).
        audit.record_from_scope(
            scope,
            action="service.updated",
            obj=service,
            previous_value=previous,
            new_value={
                "price": str(service.base_price),
                "duration": service.expected_duration_minutes,
            },
        )


class ServicePriceOverrideViewSet(viewsets.ModelViewSet):
    permission_classes = [HasCapability]
    capability_map = {"unsafe": caps.MANAGE_SERVICES}
    serializer_class = s.ServicePriceOverrideSerializer
    queryset = ServicePriceOverride.objects.select_related("vendor_service").all()
    filterset_fields = ("vendor_service", "branch", "professional")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = super().get_queryset().filter(vendor_service__organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(branch__in=[scope.branch, None])
        return queryset


class OfferViewSet(ScopedQuerysetMixin, viewsets.ModelViewSet):
    """CAT-08 -- vendor offers go live immediately; GlowHaat may suspend them."""

    permission_classes = [HasCapability]
    capability_map = {"unsafe": caps.MANAGE_SERVICES}
    serializer_class = s.OfferSerializer
    queryset = Offer.objects.prefetch_related("services", "branches").all()
    branch_lookup = None
    filterset_fields = ("is_active", "offer_type", "branches")

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        offer = serializer.save(organization=scope.organization, created_by=self.request.user)
        audit.record_from_scope(
            scope, action="offer.created", obj=offer, new_value={"name": offer.name}
        )

    @extend_schema(
        request=s.OfferEligibilityRequestSerializer,
        responses={200: s.OfferQuoteSerializer(many=True)},
    )
    @action(detail=False, methods=["post"], url_path="eligible")
    def eligible(self, request):
        """CAT-11 -- recalculate eligibility for the current booking state."""
        scope = resolve_scope(request)
        serializer = s.OfferEligibilityRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        branch = scope.branch
        if data.get("branch"):
            branch = scope.organization.branches.filter(id=data["branch"]).first()

        quotes = services.eligible_offers(
            organization=scope.organization,
            branch=branch,
            service_ids=data["services"],
            booking_value=data["booking_value"],
            when=data.get("when"),
        )
        best = services.recommend_offer(quotes)
        payload = [
            {
                "offer": quote.offer.id,
                "name": quote.offer.name,
                "offer_type": quote.offer.offer_type,
                "discount": quote.discount,
                "final_amount": quote.final_amount,
                "recommended": best is not None and quote.offer_id == best.offer_id,
            }
            for quote in quotes
        ]
        return Response(payload)
