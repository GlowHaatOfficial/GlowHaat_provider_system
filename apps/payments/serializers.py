from __future__ import annotations

from rest_framework import serializers

from apps.common.enums import PaymentKind, PaymentMethod
from apps.payments.models import (
    CommissionInvoice,
    CommissionInvoiceLine,
    CommissionPayment,
    FinancialAdjustment,
    Payment,
    PaymentMethodConfig,
    Settlement,
)


class PaymentMethodConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentMethodConfig
        fields = (
            "id",
            "method",
            "label",
            "label_bn",
            "is_enabled",
            "requires_online_verification",
            "collected_by",
            "display_order",
        )
        read_only_fields = fields


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = (
            "id",
            "booking",
            "kind",
            "method",
            "collected_by",
            "amount",
            "status",
            "confirmed_at",
            "confirmed_by",
            "gateway_reference",
            "note",
            "created_at",
        )
        read_only_fields = fields


class CashPaymentSerializer(serializers.Serializer):
    booking = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    kind = serializers.ChoiceField(
        choices=[PaymentKind.ADVANCE, PaymentKind.FINAL], default=PaymentKind.FINAL
    )
    note = serializers.CharField(required=False, allow_blank=True)


class OnlinePaymentSerializer(serializers.Serializer):
    booking = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    method = serializers.ChoiceField(choices=PaymentMethod.choices)
    gateway_reference = serializers.CharField()
    kind = serializers.ChoiceField(
        choices=[PaymentKind.ADVANCE, PaymentKind.FINAL], default=PaymentKind.FINAL
    )
    payload = serializers.DictField(required=False)


class CommissionInvoiceLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommissionInvoiceLine
        fields = ("id", "booking", "booking_value", "commission_amount", "commission_percent")
        read_only_fields = fields


class CommissionInvoiceSerializer(serializers.ModelSerializer):
    lines = CommissionInvoiceLineSerializer(many=True, read_only=True)
    total_due = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = CommissionInvoice
        fields = (
            "id",
            "invoice_number",
            "organization",
            "branch",
            "period_date",
            "gross_booking_value",
            "commission_amount",
            "late_fee_amount",
            "paid_amount",
            "total_due",
            "status",
            "due_at",
            "warned_at",
            "late_fee_applied_at",
            "restricted_at",
            "paid_at",
            "lines",
            "created_at",
        )
        read_only_fields = fields


class CommissionPaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommissionPayment
        fields = (
            "id",
            "invoice",
            "amount",
            "method",
            "status",
            "gateway_reference",
            "paid_at",
            "created_at",
        )
        read_only_fields = fields


class CommissionPaymentCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    method = serializers.ChoiceField(choices=PaymentMethod.choices)
    gateway_reference = serializers.CharField(required=False, allow_blank=True)
    payload = serializers.DictField(required=False)


class SettlementSerializer(serializers.ModelSerializer):
    class Meta:
        model = Settlement
        fields = (
            "id",
            "organization",
            "branch",
            "period_date",
            "settle_on",
            "gross_collected",
            "commission_deducted",
            "refunds",
            "other_deductions",
            "net_payable",
            "status",
            "reference",
            "paid_at",
            "hold_reason",
        )
        read_only_fields = fields


class FinancialAdjustmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = FinancialAdjustment
        fields = (
            "id",
            "booking",
            "invoice",
            "amount",
            "reason",
            "created_by",
            "approved_by",
            "created_at",
        )
        read_only_fields = ("created_by", "created_at")
