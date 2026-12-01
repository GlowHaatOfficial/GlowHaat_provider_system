from django.contrib import admin

from apps.payments.models import (
    CommissionInvoice,
    CommissionInvoiceLine,
    CommissionPayment,
    FinancialAdjustment,
    Payment,
    PaymentMethodConfig,
    Settlement,
    SettlementLine,
)


@admin.register(PaymentMethodConfig)
class PaymentMethodConfigAdmin(admin.ModelAdmin):
    list_display = ("label", "method", "is_enabled", "collected_by", "display_order")
    list_editable = ("is_enabled", "display_order")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("created_at", "booking", "kind", "method", "amount", "status")
    list_filter = ("kind", "method", "status", "collected_by")
    search_fields = ("gateway_reference", "booking__id")


class CommissionInvoiceLineInline(admin.TabularInline):
    model = CommissionInvoiceLine
    extra = 0
    readonly_fields = ("booking", "booking_value", "commission_amount", "commission_percent")
    can_delete = False


class CommissionPaymentInline(admin.TabularInline):
    model = CommissionPayment
    extra = 0
    readonly_fields = ("amount", "method", "status", "gateway_reference", "paid_at")
    can_delete = False


@admin.register(CommissionInvoice)
class CommissionInvoiceAdmin(admin.ModelAdmin):
    list_display = (
        "invoice_number",
        "organization",
        "period_date",
        "commission_amount",
        "late_fee_amount",
        "status",
        "due_at",
    )
    list_filter = ("status", "period_date")
    search_fields = ("invoice_number", "organization__legal_name")
    inlines = [CommissionInvoiceLineInline, CommissionPaymentInline]


class SettlementLineInline(admin.TabularInline):
    model = SettlementLine
    extra = 0
    readonly_fields = ("booking", "collected", "commission", "net")
    can_delete = False


@admin.register(Settlement)
class SettlementAdmin(admin.ModelAdmin):
    list_display = (
        "organization",
        "period_date",
        "settle_on",
        "gross_collected",
        "commission_deducted",
        "net_payable",
        "status",
    )
    list_filter = ("status", "period_date")
    inlines = [SettlementLineInline]


@admin.register(FinancialAdjustment)
class FinancialAdjustmentAdmin(admin.ModelAdmin):
    list_display = ("created_at", "amount", "booking", "invoice", "created_by", "approved_by")
    search_fields = ("reason",)
