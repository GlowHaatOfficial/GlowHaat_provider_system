from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from apps.bookings.models import Booking
from apps.common import capabilities as caps
from apps.common.enums import Role
from apps.common.permissions import HasCapability
from apps.common.scoping import resolve_scope
from apps.payments import serializers as s
from apps.payments import services
from apps.payments.models import (
    CommissionInvoice,
    FinancialAdjustment,
    Payment,
    PaymentMethodConfig,
    Settlement,
)


class PaymentMethodViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """12.2 -- the active channel list, so the app never hard-codes it."""

    permission_classes = [HasCapability]
    serializer_class = s.PaymentMethodConfigSerializer
    queryset = PaymentMethodConfig.objects.filter(is_enabled=True)
    pagination_class = None


class PaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = [HasCapability]
    required_capability = caps.VIEW_BOOKING_PAYMENT_STATUS
    serializer_class = s.PaymentSerializer
    queryset = Payment.objects.all()
    filterset_fields = ("booking", "status", "kind", "method")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = Payment.objects.filter(booking__organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(booking__branch=scope.branch)
        if scope.role == Role.PROFESSIONAL:
            # 12.4 -- payment status for assigned bookings only.
            queryset = queryset.filter(booking__services__professional__user=self.request.user)
        return queryset.distinct()

    def _booking(self, scope, booking_id) -> Booking:
        booking = Booking.objects.filter(organization=scope.organization, id=booking_id).first()
        if booking is None:
            raise NotFound("Booking not found.")
        if scope.branch is not None and booking.branch_id != scope.branch_id:
            raise PermissionDenied("Booking belongs to another branch.")
        return booking

    @extend_schema(request=s.CashPaymentSerializer, responses={201: s.PaymentSerializer})
    @action(detail=False, methods=["post"])
    def cash(self, request):
        """12.2 -- Receptionist confirms business-vendor cash; independents confirm their own."""
        scope = resolve_scope(request)
        if not scope.can(caps.CONFIRM_CASH):
            raise PermissionDenied("This role may not confirm cash payments (5.2).")
        serializer = s.CashPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payment = services.record_cash_payment(
            scope=scope,
            booking=self._booking(scope, data["booking"]),
            amount=data["amount"],
            kind=data["kind"],
            note=data.get("note", ""),
        )
        return Response(s.PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=s.OnlinePaymentSerializer, responses={201: s.PaymentSerializer})
    @action(detail=False, methods=["post"], url_path="online")
    def online(self, request):
        """Gateway confirmation. Idempotent on ``gateway_reference`` (22)."""
        if not getattr(request.user, "is_glowhaat_staff", False):
            raise PermissionDenied("Online confirmations are recorded by GlowHaat/the gateway.")
        serializer = s.OnlinePaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        booking = Booking.objects.filter(id=data["booking"]).first()
        if booking is None:
            raise NotFound("Booking not found.")
        payment = services.record_online_payment(
            booking=booking,
            amount=data["amount"],
            method=data["method"],
            gateway_reference=data["gateway_reference"],
            payload=data.get("payload"),
            kind=data["kind"],
        )
        return Response(s.PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)


class CommissionInvoiceViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """FIN-01 -- dynamic Commission Payable status and invoice detail."""

    permission_classes = [HasCapability]
    required_capability = caps.VIEW_BRANCH_FINANCIALS
    serializer_class = s.CommissionInvoiceSerializer
    queryset = CommissionInvoice.objects.all()
    filterset_fields = ("status", "period_date", "branch")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = CommissionInvoice.objects.filter(
            organization=scope.organization
        ).prefetch_related("lines")
        if scope.branch is not None:
            queryset = queryset.filter(branch__in=[scope.branch, None])
        return queryset

    @extend_schema(
        request=s.CommissionPaymentCreateSerializer, responses={201: s.CommissionPaymentSerializer}
    )
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """FIN-03 -- the vendor pays the invoice online from inside the app."""
        scope = resolve_scope(request)
        if not scope.can(caps.VIEW_ORG_FINANCIALS) and not scope.can(caps.VIEW_BRANCH_FINANCIALS):
            raise PermissionDenied("Not permitted to pay commission invoices.")
        serializer = s.CommissionPaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payment = services.pay_commission_invoice(
            invoice=self.get_object(),
            amount=data["amount"],
            method=data["method"],
            gateway_reference=data.get("gateway_reference", ""),
            payload=data.get("payload"),
            recorded_by=request.user,
        )
        return Response(s.CommissionPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path="payable")
    def payable(self, request):
        """Summary tile for the dashboard: what is owed and how overdue it is."""
        queryset = self.get_queryset().exclude(status__in=["paid", "void"])
        total = sum((invoice.total_due for invoice in queryset), 0)
        return Response(
            {
                "outstanding_invoices": queryset.count(),
                "total_due": total,
                "invoices": s.CommissionInvoiceSerializer(queryset, many=True).data,
            }
        )


class SettlementViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = [HasCapability]
    required_capability = caps.VIEW_BRANCH_FINANCIALS
    serializer_class = s.SettlementSerializer
    queryset = Settlement.objects.all()
    filterset_fields = ("status", "period_date", "branch")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        queryset = Settlement.objects.filter(organization=scope.organization)
        if scope.branch is not None:
            queryset = queryset.filter(branch__in=[scope.branch, None])
        return queryset


class FinancialAdjustmentViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    permission_classes = [HasCapability]
    required_capability = caps.VIEW_ORG_FINANCIALS
    serializer_class = s.FinancialAdjustmentSerializer
    queryset = FinancialAdjustment.objects.all()
    filterset_fields = ("booking", "invoice")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        return FinancialAdjustment.objects.filter(
            booking__organization=scope.organization
        ) | FinancialAdjustment.objects.filter(invoice__organization=scope.organization)

    def perform_create(self, serializer):
        scope = resolve_scope(self.request)
        services.record_adjustment(
            scope=scope,
            amount=serializer.validated_data["amount"],
            reason=serializer.validated_data["reason"],
            booking=serializer.validated_data.get("booking"),
            invoice=serializer.validated_data.get("invoice"),
            approved_by=serializer.validated_data.get("approved_by"),
        )
