from __future__ import annotations

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from apps.bookings import serializers as s
from apps.bookings import services
from apps.bookings.models import (
    AdditionalServiceRequest,
    Booking,
    BookingService,
    Customer,
)
from apps.catalog.models import Offer, VendorService
from apps.common import capabilities as caps
from apps.common.enums import BookingSource, Role
from apps.common.permissions import HasCapability, IsVendorUser
from apps.common.scoping import resolve_scope
from apps.professionals.models import Professional


class BookingScopeMixin:
    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["scope"] = resolve_scope(self.request)
        return context

    def scoped_bookings(self):
        scope = resolve_scope(self.request)
        queryset = Booking.objects.filter(organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(branch=scope.branch)
        if scope.role == Role.PROFESSIONAL:
            # 5.2 -- a professional sees only their assigned work.
            queryset = queryset.filter(services__professional__user=self.request.user).distinct()
        return queryset


class BookingViewSet(
    BookingScopeMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [HasCapability]
    capability_map = {
        "create": caps.CREATE_OFFPLATFORM_APPOINTMENT,
        "reschedule": caps.MANAGE_BOOKINGS,
        "cancel": caps.MANAGE_BOOKINGS,
        "no_show": caps.MANAGE_BOOKINGS,
        "arrive": caps.RECORD_ARRIVAL,
        "complete": caps.MANAGE_BOOKINGS,
        "reassign": caps.MANAGE_BOOKINGS,
    }
    serializer_class = s.BookingSerializer
    queryset = Booking.objects.all()  # replaced per-request by get_queryset()
    filterset_fields = ("status", "source", "branch")
    search_fields = ("customer__full_name", "customer__phone", "external_reference")
    ordering_fields = ("scheduled_start", "created_at")

    def get_queryset(self):
        return (
            self.scoped_bookings()
            .select_related("branch", "customer", "offer")
            .prefetch_related("services__vendor_service", "services__professional")
        )

    def _lines(self, scope, payload) -> list[services.LineRequest]:
        lines: list[services.LineRequest] = []
        for raw in payload:
            service = VendorService.objects.filter(
                organization=scope.organization, id=raw["service"]
            ).first()
            if service is None:
                raise NotFound(f"Service {raw['service']} not found.")
            professional = None
            if raw.get("professional"):
                professional = Professional.objects.filter(
                    organization=scope.organization, id=raw["professional"]
                ).first()
                if professional is None:
                    raise NotFound(f"Professional {raw['professional']} not found.")
            lines.append(
                services.LineRequest(
                    vendor_service=service,
                    start=raw["start"],
                    professional=professional,
                    customer_selected=raw.get("customer_selected", False),
                    duration_minutes=raw.get("duration_minutes"),
                )
            )
        return lines

    @extend_schema(request=s.BookingCreateSerializer, responses={201: s.BookingSerializer})
    def create(self, request):
        """CAL-02/CAL-06 -- off-platform appointment or same-day booking entry."""
        scope = resolve_scope(request)
        serializer = s.BookingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        offer = None
        if data.get("offer"):
            offer = Offer.objects.filter(organization=scope.organization, id=data["offer"]).first()

        lines = self._lines(scope, data["lines"])
        approver = request.user if data.get("allow_override") else None
        if data.get("allow_override") and not scope.can(caps.APPROVE_OVERRIDE):
            raise PermissionDenied(
                "Only owner/central management or a branch manager may override."
            )

        common = {
            "scope": scope,
            "lines": lines,
            "offer": offer,
            "note": data.get("note", ""),
            "external_reference": data.get("external_reference", ""),
            "allow_override": data.get("allow_override", False),
            "approver": approver,
        }

        if data["source"] == BookingSource.GLOWHAAT or data.get("customer"):
            customer = Customer.objects.filter(id=data["customer"]).first()
            if customer is None:
                raise NotFound("Customer not found.")
            booking = services.create_booking(customer=customer, source=data["source"], **common)
        else:
            booking = services.create_off_platform_booking(
                customer_data=data["customer_details"], source=data["source"], **common
            )
        return Response(
            s.BookingSerializer(booking, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def arrive(self, request, pk=None):
        scope = resolve_scope(request)
        booking = services.record_arrival(scope=scope, booking=self.get_object())
        return Response(s.BookingSerializer(booking, context=self.get_serializer_context()).data)

    @extend_schema(request=s.RescheduleSerializer)
    @action(detail=True, methods=["post"])
    def reschedule(self, request, pk=None):
        scope = resolve_scope(request)
        serializer = s.RescheduleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        approver = None
        if data["approve_override"]:
            if not scope.can(caps.APPROVE_OVERRIDE):
                raise PermissionDenied("You may not approve an override for this branch (9.3).")
            approver = request.user
        booking = services.reschedule_booking(
            scope=scope,
            booking=self.get_object(),
            new_start=data["new_start"],
            reason=data.get("reason", ""),
            approver=approver,
        )
        return Response(s.BookingSerializer(booking, context=self.get_serializer_context()).data)

    @extend_schema(request=s.CancelSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        scope = resolve_scope(request)
        serializer = s.CancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        professional = None
        if data.get("professional"):
            professional = Professional.objects.filter(
                organization=scope.organization, id=data["professional"]
            ).first()
        booking = services.cancel_booking(
            scope=scope,
            booking=self.get_object(),
            by_vendor=data["by_vendor"],
            reason=data["reason"],
            professional=professional,
        )
        return Response(s.BookingSerializer(booking, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"], url_path="no-show")
    def no_show(self, request, pk=None):
        scope = resolve_scope(request)
        booking = services.record_customer_no_show(
            scope=scope, booking=self.get_object(), reason=request.data.get("reason", "")
        )
        return Response(s.BookingSerializer(booking, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        scope = resolve_scope(request)
        booking = services.complete_booking(scope=scope, booking=self.get_object())
        return Response(s.BookingSerializer(booking, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["get"])
    def changes(self, request, pk=None):
        """CAL-07 -- complete booking change history."""
        booking = self.get_object()
        return Response(s.BookingChangeSerializer(booking.changes.all(), many=True).data)

    @extend_schema(
        request=s.AdditionalServiceCreateSerializer,
        responses={201: s.AdditionalServiceRequestSerializer},
    )
    @action(detail=True, methods=["post"], url_path="addons")
    def addons(self, request, pk=None):
        """ADD-01/ADD-02 -- a vendor-initiated add-on represents a customer request."""
        scope = resolve_scope(request)
        serializer = s.AdditionalServiceCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        service = VendorService.objects.filter(
            organization=scope.organization, id=data["service"]
        ).first()
        if service is None:
            raise NotFound("Service not found.")
        professional = None
        if data.get("professional"):
            professional = Professional.objects.filter(
                organization=scope.organization, id=data["professional"]
            ).first()

        request_obj = services.propose_additional_service(
            scope=scope,
            booking=self.get_object(),
            vendor_service=service,
            professional=professional,
            start=data.get("start"),
            initiated_by_customer=data["initiated_by_customer"],
        )
        return Response(
            s.AdditionalServiceRequestSerializer(request_obj).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        parameters=[s.CalendarQuerySerializer], responses={200: s.BookingSerializer(many=True)}
    )
    @action(detail=False, methods=["get"])
    def calendar(self, request):
        """CAL-01 -- day/week/month calendar with the filters the product plan lists."""
        query = s.CalendarQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data

        queryset = self.get_queryset().filter(
            scheduled_start__date__gte=data["date_from"],
            scheduled_start__date__lte=data["date_to"],
        )
        if data.get("professional"):
            queryset = queryset.filter(services__professional_id=data["professional"]).distinct()
        if data.get("status"):
            queryset = queryset.filter(status=data["status"])
        if data.get("source"):
            queryset = queryset.filter(source=data["source"])

        page = self.paginate_queryset(queryset.order_by("scheduled_start"))
        serializer = s.BookingSerializer(
            page if page is not None else queryset,
            many=True,
            context=self.get_serializer_context(),
        )
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)


class BookingServiceViewSet(
    BookingScopeMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Service execution. Only the assigned professional may drive these (EXE-01)."""

    permission_classes = [IsVendorUser]
    serializer_class = s.BookingServiceSerializer
    queryset = BookingService.objects.all()
    filterset_fields = ("status", "booking", "professional", "is_addon")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = BookingService.objects.filter(
            booking__organization=scope.organization
        ).select_related("booking", "vendor_service", "professional")
        if scope.branch is not None:
            queryset = queryset.filter(booking__branch=scope.branch)
        if scope.role == Role.PROFESSIONAL:
            queryset = queryset.filter(professional__user=self.request.user)
        return queryset

    @action(detail=True, methods=["post"], url_path="request-otp")
    def request_otp(self, request, pk=None):
        """10.4 step 2 -- the Customer App presents or receives the code."""
        issued = services.issue_service_otp(booking_service=self.get_object())
        payload = {"detail": "Code issued to the customer.", "expires_at": issued.otp.expires_at}
        if settings.DEBUG:
            payload["debug_code"] = issued.code
        return Response(payload)

    @extend_schema(request=s.OtpCodeSerializer)
    @action(detail=True, methods=["post"], url_path="verify-otp")
    def verify_otp(self, request, pk=None):
        serializer = s.OtpCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        line = services.verify_service_otp(
            user=request.user,
            booking_service=self.get_object(),
            code=serializer.validated_data["code"],
        )
        return Response(s.BookingServiceSerializer(line).data)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        line = services.start_service(user=request.user, booking_service=self.get_object())
        return Response(s.BookingServiceSerializer(line).data)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        line = services.pause_service(user=request.user, booking_service=self.get_object())
        return Response(s.BookingServiceSerializer(line).data)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        line = services.resume_service(user=request.user, booking_service=self.get_object())
        return Response(s.BookingServiceSerializer(line).data)

    @action(detail=True, methods=["post"])
    def finish(self, request, pk=None):
        line = services.finish_service(user=request.user, booking_service=self.get_object())
        return Response(s.BookingServiceSerializer(line).data)

    @extend_schema(request=s.ReassignSerializer)
    @action(detail=True, methods=["post"])
    def reassign(self, request, pk=None):
        scope = resolve_scope(request)
        if not scope.can(caps.MANAGE_BOOKINGS):
            raise PermissionDenied("Manage Bookings permission is required.")
        serializer = s.ReassignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        professional = Professional.objects.filter(
            organization=scope.organization, id=serializer.validated_data["professional"]
        ).first()
        if professional is None:
            raise NotFound("Professional not found.")
        line = services.reassign_professional(
            scope=scope,
            booking_service=self.get_object(),
            professional=professional,
            reason=serializer.validated_data.get("reason", ""),
        )
        return Response(s.BookingServiceSerializer(line).data)


class AdditionalServiceRequestViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    permission_classes = [IsVendorUser]
    serializer_class = s.AdditionalServiceRequestSerializer
    queryset = AdditionalServiceRequest.objects.all()
    filterset_fields = ("state", "booking")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = AdditionalServiceRequest.objects.filter(
            booking__organization=scope.organization
        ).select_related("booking", "vendor_service", "professional")
        if scope.branch is not None:
            queryset = queryset.filter(booking__branch=scope.branch)
        return queryset

    @action(detail=True, methods=["post"], url_path="customer-confirm")
    def customer_confirm(self, request, pk=None):
        """ADD-03/ADD-04 -- customer confirms the revision, then a second OTP is issued."""
        request_obj, issued = services.confirm_additional_service_by_customer(
            request_obj=self.get_object()
        )
        payload = s.AdditionalServiceRequestSerializer(request_obj).data
        payload["otp_expires_at"] = issued.otp.expires_at
        if settings.DEBUG:
            payload["debug_code"] = issued.code
        return Response(payload)

    @extend_schema(request=s.OtpCodeSerializer)
    @action(detail=True, methods=["post"], url_path="verify-otp")
    def verify_otp(self, request, pk=None):
        serializer = s.OtpCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request_obj = services.verify_additional_service_otp(
            user=request.user,
            request_obj=self.get_object(),
            code=serializer.validated_data["code"],
        )
        return Response(s.AdditionalServiceRequestSerializer(request_obj).data)


class CustomerViewSet(
    BookingScopeMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """16 -- view-only CRM: vendors never edit the customer's master profile."""

    permission_classes = [HasCapability]
    required_capability = caps.VIEW_CUSTOMER_RECORDS
    serializer_class = s.CustomerSerializer
    queryset = Customer.objects.all()
    search_fields = ("full_name", "phone")

    def get_queryset(self):
        booking_customers = self.scoped_bookings().values_list("customer_id", flat=True)
        return Customer.objects.filter(id__in=list(booking_customers)).distinct()

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        """Automatically generated booking/service history (16)."""
        customer = self.get_object()
        bookings = self.scoped_bookings().filter(customer=customer).order_by("-scheduled_start")
        return Response(
            s.BookingSerializer(
                bookings[:100], many=True, context=self.get_serializer_context()
            ).data
        )
