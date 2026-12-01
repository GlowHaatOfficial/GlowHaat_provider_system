from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.audit import services as audit
from apps.common import capabilities as caps
from apps.common.permissions import HasCapability, IsVendorUser
from apps.common.scoping import ScopedQuerysetMixin, resolve_scope
from apps.organizations import serializers as s
from apps.organizations import services
from apps.organizations.models import (
    Branch,
    Restriction,
    SettlementAccount,
    VendorOrganization,
    VerificationDocument,
)


def _require_glowhaat(request):
    if not getattr(request.user, "is_glowhaat_staff", False):
        raise PermissionDenied("GlowHaat staff only.")


class OrganizationViewSet(viewsets.GenericViewSet):
    """The caller's own organization plus the onboarding gate."""

    permission_classes = [IsVendorUser]
    serializer_class = s.VendorOrganizationSerializer
    queryset = VendorOrganization.objects.all()

    @action(detail=False, methods=["get", "patch"], url_path="me")
    def me(self, request):
        scope = resolve_scope(request)
        organization = scope.organization
        if request.method == "GET":
            return Response(s.VendorOrganizationSerializer(organization).data)

        if not scope.can(caps.MANAGE_BRANCHES):
            raise PermissionDenied("Only owner/central management may edit the organization.")
        serializer = s.VendorOrganizationSerializer(organization, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        previous = s.VendorOrganizationSerializer(organization).data
        serializer.save()
        audit.record_from_scope(
            scope,
            action="organization.updated",
            obj=organization,
            previous_value={"legal_name": previous["legal_name"]},
            new_value={"legal_name": serializer.data["legal_name"]},
        )
        return Response(serializer.data)

    @extend_schema(responses={200: s.OnboardingStateSerializer})
    @action(detail=False, methods=["get"], url_path="me/onboarding")
    def onboarding(self, request):
        scope = resolve_scope(request)
        organization = scope.organization
        missing = services.missing_onboarding_items(organization)
        payload = {
            "status": organization.onboarding_status,
            "missing": missing,
            "can_submit": not missing and organization.onboarding_status in services.SUBMITTABLE,
            "history": s.OnboardingEventSerializer(
                organization.onboarding_events.all()[:50], many=True
            ).data,
        }
        return Response(payload)

    @action(detail=False, methods=["post"], url_path="me/submit")
    def submit(self, request):
        scope = resolve_scope(request)
        if not scope.can(caps.MANAGE_BRANCHES):
            raise PermissionDenied("Only owner/central management may submit for review.")
        organization = services.submit_onboarding(
            organization=scope.organization, actor=request.user
        )
        return Response(s.VendorOrganizationSerializer(organization).data)

    # --- GlowHaat-side decisions (21.2) ---
    @extend_schema(request=s.ReviewDecisionSerializer)
    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        _require_glowhaat(request)
        serializer = s.ReviewDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = services.review_onboarding(
            organization=self.get_object(),
            decision=serializer.validated_data["decision"],
            reason=serializer.validated_data.get("reason", ""),
            actor=request.user,
        )
        return Response(s.VendorOrganizationSerializer(organization).data)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        _require_glowhaat(request)
        organization = services.activate_organization(
            organization=self.get_object(), actor=request.user
        )
        return Response(s.VendorOrganizationSerializer(organization).data)


class BranchViewSet(
    ScopedQuerysetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """4.2 -- branch requests; only GlowHaat approval makes a branch bookable."""

    permission_classes = [HasCapability]
    capability_map = {"create": caps.MANAGE_BRANCHES, "unsafe": caps.MANAGE_BRANCHES}
    serializer_class = s.BranchSerializer
    queryset = Branch.objects.select_related("organization").all()
    branch_lookup = "id"
    filterset_fields = ("status", "city")
    search_fields = ("name", "area", "city")

    def scope_queryset(self, queryset):
        scope = self.scope
        queryset = queryset.filter(organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(id=scope.branch_id)
        return queryset

    def create(self, request):
        scope = resolve_scope(request)
        serializer = s.BranchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = services.request_branch(scope=scope, **serializer.validated_data)
        return Response(s.BranchSerializer(branch).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=s.BranchClosureSerializer)
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        scope = resolve_scope(request)
        serializer = s.BranchClosureSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = services.close_branch(
            scope=scope,
            branch=self.get_object(),
            permanent=serializer.validated_data["permanent"],
            note=serializer.validated_data.get("note", ""),
        )
        return Response(s.BranchSerializer(branch).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        scope = resolve_scope(request)
        branch = services.reopen_branch(scope=scope, branch=self.get_object())
        return Response(s.BranchSerializer(branch).data)

    @extend_schema(request=s.ReviewDecisionSerializer)
    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        _require_glowhaat(request)
        serializer = s.ReviewDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = services.review_branch(
            branch=self.get_object(),
            decision=serializer.validated_data["decision"],
            reason=serializer.validated_data.get("reason", ""),
            actor=request.user,
        )
        return Response(s.BranchSerializer(branch).data)


class VerificationDocumentViewSet(ScopedQuerysetMixin, viewsets.ModelViewSet):
    permission_classes = [HasCapability]
    capability_map = {"safe": caps.VIEW_BRANCH_FINANCIALS, "unsafe": caps.MANAGE_BRANCHES}
    serializer_class = s.VerificationDocumentSerializer
    queryset = VerificationDocument.objects.all()
    branch_lookup = None
    filterset_fields = ("document_type", "status", "branch")

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        document = serializer.save(organization=scope.organization)
        audit.record_from_scope(
            scope,
            action="document.uploaded",
            obj=document,
            new_value={"type": document.document_type},
        )


class SettlementAccountViewSet(ScopedQuerysetMixin, viewsets.ModelViewSet):
    permission_classes = [HasCapability]
    capability_map = {"safe": caps.VIEW_ORG_FINANCIALS, "unsafe": caps.MANAGE_BRANCHES}
    serializer_class = s.SettlementAccountSerializer
    queryset = SettlementAccount.objects.all()
    branch_lookup = None

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        account = serializer.save(organization=scope.organization)
        audit.record_from_scope(scope, action="settlement_account.added", obj=account)


class RestrictionViewSet(
    ScopedQuerysetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """Vendors can see why new bookings are blocked, but cannot lift it (19.3)."""

    permission_classes = [IsVendorUser]
    serializer_class = s.RestrictionSerializer
    queryset = Restriction.objects.select_related("branch").all()
    filterset_fields = ("restriction_type", "branch")

    def scope_queryset(self, queryset):
        scope = self.scope
        queryset = queryset.filter(organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(branch__in=[scope.branch, None])
        return queryset
