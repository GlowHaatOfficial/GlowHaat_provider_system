from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common import capabilities as caps
from apps.common.models import PlatformConfig
from apps.common.permissions import HasCapability
from apps.common.scoping import resolve_scope
from apps.reliability import serializers as s
from apps.reliability import services
from apps.reliability.models import (
    ImprovementSuggestion,
    PenaltyPoint,
    VendorScoreSnapshot,
)


class VendorClassificationView(APIView):
    """14.2 -- classification, trend and suggestions for the vendor's own scope."""

    permission_classes = [HasCapability]
    required_capability = caps.VIEW_RELIABILITY
    serializer_class = s.VendorClassificationSerializer

    @extend_schema(responses={200: s.VendorClassificationSerializer})
    def get(self, request):
        scope = resolve_scope(request)
        config = PlatformConfig.load()
        branch = scope.branch

        snapshots = VendorScoreSnapshot.objects.filter(
            organization=scope.organization, branch=branch
        ).order_by("-created_at")[:2]
        classification = snapshots[0].band if snapshots else scope.organization.reliability_band
        trend = "flat"
        if len(snapshots) == 2:
            if snapshots[0].score > snapshots[1].score:
                trend = "improving"
            elif snapshots[0].score < snapshots[1].score:
                trend = "declining"

        suggestions = ImprovementSuggestion.objects.filter(
            organization=scope.organization, branch=branch, is_resolved=False
        )
        payload = {
            "scope": branch.name if branch else "organization",
            "classification": classification,
            "trend": trend,
            "penalty_points": services.active_penalty_points(
                organization=scope.organization, branch=branch
            ),
            "warning_threshold": config.penalty_warning_points,
            "suspension_threshold": config.penalty_suspension_points,
            "suggestions": s.ImprovementSuggestionSerializer(suggestions, many=True).data,
        }
        return Response(payload)


class PenaltyPointViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_classes = [HasCapability]
    required_capability = caps.VIEW_RELIABILITY
    serializer_class = s.PenaltyPointSerializer
    queryset = PenaltyPoint.objects.all()
    filterset_fields = ("incident", "branch", "professional", "is_excluded")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = PenaltyPoint.objects.filter(organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(branch=scope.branch)
        return queryset


class VendorScoreSnapshotViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """Exact scores, components and inputs: GlowHaat administrators only (14.2)."""

    serializer_class = s.VendorScoreSnapshotSerializer
    queryset = VendorScoreSnapshot.objects.all()
    filterset_fields = ("organization", "branch", "band")

    def get_queryset(self):
        if not getattr(self.request.user, "is_glowhaat_staff", False):
            raise PermissionDenied("Exact reliability data is restricted to GlowHaat staff.")
        return super().get_queryset()

    @action(detail=False, methods=["post"])
    def recalculate(self, request):
        if not getattr(request.user, "is_glowhaat_staff", False):
            raise PermissionDenied("GlowHaat staff only.")
        scope = resolve_scope(request)
        snapshot = services.recalculate_organization(organization=scope.organization)
        return Response(s.VendorScoreSnapshotSerializer(snapshot).data)
