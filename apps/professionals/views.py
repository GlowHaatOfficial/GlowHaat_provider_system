from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from apps.audit import services as audit
from apps.catalog.models import VendorService
from apps.common import capabilities as caps
from apps.common.enums import Role
from apps.common.permissions import HasCapability, IsVendorUser
from apps.common.scoping import resolve_scope
from apps.professionals import serializers as s
from apps.professionals import services
from apps.professionals.models import (
    AssignmentDecision,
    AvailabilityException,
    AvailabilityRule,
    BlockedPeriod,
    Professional,
    ProfessionalService,
)


class OrganizationScopedMixin:
    """Scope to the caller's organization/branch; professionals see only themselves."""

    organization_path = "organization"
    branch_path = "branch"
    professional_path = "id"

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = super().get_queryset().filter(**{self.organization_path: scope.organization})
        if scope.branch is not None:
            queryset = queryset.filter(**{self.branch_path: scope.branch})
        if scope.role == Role.PROFESSIONAL:
            own = Professional.objects.filter(user=self.request.user).values_list("id", flat=True)
            queryset = queryset.filter(**{f"{self.professional_path}__in": list(own)})
        return queryset


class ProfessionalViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    permission_classes = [HasCapability]
    capability_map = {"unsafe": caps.MANAGE_PROFESSIONALS}
    serializer_class = s.ProfessionalSerializer
    queryset = (
        Professional.objects.select_related("branch", "user")
        .prefetch_related("professional_services__vendor_service")
        .all()
    )
    filterset_fields = ("branch", "is_active")
    search_fields = ("display_name", "specialization")

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        professional = serializer.save(organization=scope.organization)
        audit.record_from_scope(
            scope,
            action="professional.created",
            obj=professional,
            new_value={"display_name": professional.display_name},
        )

    @extend_schema(
        parameters=[s.AvailabilityQuerySerializer],
        responses={200: s.AvailableProfessionalSerializer(many=True)},
    )
    @action(detail=False, methods=["get"], url_path="available")
    def available(self, request):
        """Qualified professionals free for the whole expected duration (PRO-04)."""
        scope = resolve_scope(request)
        query = s.AvailabilityQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data

        branch = scope.branch
        if data.get("branch"):
            branch = scope.organization.branches.filter(id=data["branch"]).first()
        if branch is None:
            raise NotFound("Select a branch (header X-Branch-Id or ?branch=).")

        service = VendorService.objects.filter(
            organization=scope.organization, id=data["service"]
        ).first()
        if service is None:
            raise NotFound("Service not found in this organization.")

        duration = data.get("duration_minutes") or service.duration_for(branch=branch)
        found = services.available_professionals(
            branch=branch,
            vendor_service=service,
            start=data["start"],
            duration_minutes=duration,
        )
        payload = [
            {
                "id": professional.id,
                "display_name": professional.display_name,
                "specialization": professional.specialization,
                "price": service.price_for(branch=branch, professional=professional),
                "duration_minutes": service.duration_for(branch=branch, professional=professional),
            }
            for professional in found
        ]
        return Response(payload)


class ProfessionalServiceViewSet(viewsets.ModelViewSet):
    permission_classes = [HasCapability]
    capability_map = {"unsafe": caps.MANAGE_PROFESSIONALS}
    serializer_class = s.ProfessionalServiceSerializer
    queryset = ProfessionalService.objects.select_related("professional", "vendor_service").all()
    filterset_fields = ("professional", "vendor_service", "is_qualified")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = super().get_queryset().filter(professional__organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(professional__branch=scope.branch)
        return queryset


class ScheduleViewSetMixin(OrganizationScopedMixin):
    """PRO-03 -- only Owner/Branch Manager/Receptionist may edit schedules."""

    permission_classes = [HasCapability]
    capability_map = {"unsafe": caps.MANAGE_SCHEDULES}
    organization_path = "professional__organization"
    branch_path = "professional__branch"
    professional_path = "professional"


class AvailabilityRuleViewSet(ScheduleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = s.AvailabilityRuleSerializer
    queryset = AvailabilityRule.objects.select_related("professional").all()
    filterset_fields = ("professional", "weekday", "is_active")

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        rule = serializer.save()
        audit.record_from_scope(
            scope,
            action="availability.rule_created",
            obj=rule,
            new_value={
                "professional": str(rule.professional_id),
                "weekday": rule.weekday,
                "window": f"{rule.start_time}-{rule.end_time}",
            },
        )


class AvailabilityExceptionViewSet(ScheduleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = s.AvailabilityExceptionSerializer
    queryset = AvailabilityException.objects.select_related("professional").all()
    filterset_fields = ("professional", "date", "is_available")


class BlockedPeriodViewSet(ScheduleViewSetMixin, viewsets.ModelViewSet):
    serializer_class = s.BlockedPeriodSerializer
    queryset = BlockedPeriod.objects.select_related("professional").all()
    filterset_fields = ("professional",)

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        block = serializer.save(created_by=self.request.user)
        audit.record_from_scope(
            scope,
            action="availability.blocked",
            obj=block,
            new_value={"from": str(block.starts_at), "to": str(block.ends_at)},
        )


class AssignmentDecisionViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """8.2 acceptance -- assignment and reassignment decisions are auditable."""

    permission_classes = [IsVendorUser]
    serializer_class = s.AssignmentDecisionSerializer
    queryset = AssignmentDecision.objects.select_related("professional").all()
    filterset_fields = ("professional", "method", "booking_service")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = super().get_queryset().filter(professional__organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(professional__branch=scope.branch)
        return queryset
