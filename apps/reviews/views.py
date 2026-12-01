from __future__ import annotations

from django.db.models import Avg, Count
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.audit import services as audit
from apps.common.enums import Role, TicketStatus
from apps.common.models import PlatformConfig
from apps.common.permissions import IsVendorUser
from apps.common.scoping import resolve_scope
from apps.reviews import serializers as s
from apps.reviews.models import Complaint, Review, SupportTicket, TicketMessage


class ReviewViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """15.1 -- read-only for vendors, scoped to branch and professional."""

    permission_classes = [IsVendorUser]
    serializer_class = s.ReviewSerializer
    queryset = Review.objects.all()
    filterset_fields = ("branch", "rating", "is_published")
    ordering_fields = ("created_at", "rating")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = Review.objects.filter(
            organization=scope.organization, is_published=True
        ).prefetch_related("lines")
        if scope.branch is not None:
            queryset = queryset.filter(branch=scope.branch)
        if scope.role == Role.PROFESSIONAL:
            queryset = queryset.filter(lines__professional__user=self.request.user).distinct()
        return queryset

    @extend_schema(responses={200: s.RatingSummarySerializer})
    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Overall, service-specific and professional-level averages (15.1)."""
        queryset = self.get_queryset()
        overall = queryset.aggregate(average=Avg("rating"), count=Count("id"))
        by_service = (
            queryset.values("lines__booking_service__vendor_service__name")
            .annotate(average=Avg("lines__rating"), count=Count("lines__id"))
            .order_by()
        )
        by_professional = (
            queryset.values("lines__professional__display_name")
            .annotate(average=Avg("lines__rating"), count=Count("lines__id"))
            .order_by()
        )
        scope = resolve_scope(request)
        return Response(
            {
                "scope": scope.branch.name if scope.branch else "organization",
                "average": round(overall["average"] or 0, 2),
                "count": overall["count"],
                "breakdown": {
                    "by_service": list(by_service),
                    "by_professional": list(by_professional),
                },
            }
        )


class ComplaintViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """15.2 -- complaints are opened with GlowHaat, so vendors only read them."""

    permission_classes = [IsVendorUser]
    serializer_class = s.ComplaintSerializer
    queryset = Complaint.objects.all()
    filterset_fields = ("status", "complaint_type", "branch")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        if scope.role in {Role.PROFESSIONAL, Role.RECEPTIONIST}:
            return Complaint.objects.none()
        queryset = Complaint.objects.filter(organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(branch=scope.branch)
        return queryset


class SupportTicketViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsVendorUser]
    serializer_class = s.SupportTicketSerializer
    queryset = SupportTicket.objects.all()
    filterset_fields = ("status", "category", "priority", "branch")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = SupportTicket.objects.filter(organization=scope.organization).prefetch_related(
            "messages"
        )
        if scope.branch is not None:
            queryset = queryset.filter(branch__in=[scope.branch, None])
        if scope.role in {Role.PROFESSIONAL, Role.RECEPTIONIST}:
            # SUP-03 -- only tickets they created or are assigned to.
            queryset = queryset.filter(created_by=self.request.user) | queryset.filter(
                assigned_to=self.request.user
            )
        return queryset.distinct()

    @extend_schema(
        request=s.SupportTicketCreateSerializer, responses={201: s.SupportTicketSerializer}
    )
    def create(self, request):
        scope = resolve_scope(request)
        serializer = s.SupportTicketCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ticket = SupportTicket.objects.create(
            organization=scope.organization,
            branch=scope.branch,
            category=data["category"],
            subject=data["subject"],
            description=data["description"],
            priority=data["priority"],
            created_by=request.user,
            booking_id=data.get("booking"),
            payment_id=data.get("payment"),
            commission_invoice_id=data.get("commission_invoice"),
            professional_id=data.get("professional"),
            review_id=data.get("review"),
        )
        audit.record_from_scope(
            scope,
            action="support.ticket_created",
            obj=ticket,
            new_value={"subject": ticket.subject},
        )
        return Response(
            s.SupportTicketSerializer(ticket, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=s.TicketMessageSerializer, responses={201: s.TicketMessageSerializer})
    @action(detail=True, methods=["post"])
    def messages(self, request, pk=None):
        ticket = self.get_object()
        serializer = s.TicketMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        message = TicketMessage.objects.create(
            ticket=ticket,
            author=request.user,
            body=serializer.validated_data["body"],
            attachment=serializer.validated_data.get("attachment"),
            is_internal=False,
        )
        if ticket.status in {TicketStatus.WAITING_VENDOR, TicketStatus.RESOLVED}:
            ticket.status = TicketStatus.IN_REVIEW
            ticket.save(update_fields=["status", "updated_at"])
        return Response(s.TicketMessageSerializer(message).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """SUP-05 -- a resolved ticket may be reopened within 72 hours."""
        ticket = self.get_object()
        if ticket.status != TicketStatus.RESOLVED or ticket.resolved_at is None:
            raise ValidationError({"detail": "Only a resolved ticket can be reopened."})
        window = PlatformConfig.load().ticket_reopen_hours
        hours = (timezone.now() - ticket.resolved_at).total_seconds() / 3600
        if hours > window:
            raise ValidationError({"detail": f"The {window}-hour reopen window has passed."})
        ticket.status = TicketStatus.IN_REVIEW
        ticket.reopened_at = timezone.now()
        ticket.save(update_fields=["status", "reopened_at", "updated_at"])
        return Response(s.SupportTicketSerializer(ticket, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        """SUP-04 -- GlowHaat controls assignment, escalation and closure."""
        if not getattr(request.user, "is_glowhaat_staff", False):
            raise PermissionDenied("GlowHaat staff only.")
        ticket = self.get_object()
        ticket.assigned_to = request.user
        ticket.status = TicketStatus.ASSIGNED
        ticket.save(update_fields=["assigned_to", "status", "updated_at"])
        return Response(s.SupportTicketSerializer(ticket, context={"request": request}).data)
