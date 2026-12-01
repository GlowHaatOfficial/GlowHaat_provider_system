from django.contrib import admin

from apps.bookings.models import (
    AdditionalServiceRequest,
    Booking,
    BookingChange,
    BookingService,
    Customer,
    TimingEvent,
)


class BookingServiceInline(admin.TabularInline):
    model = BookingService
    extra = 0
    fields = (
        "vendor_service",
        "professional",
        "scheduled_start",
        "expected_duration_minutes",
        "price",
        "status",
    )
    readonly_fields = fields
    show_change_link = True
    can_delete = False


class BookingChangeInline(admin.TabularInline):
    model = BookingChange
    extra = 0
    fields = ("change_type", "requested_by", "approved_by", "reason", "created_at")
    readonly_fields = fields
    can_delete = False


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = (
        "scheduled_start",
        "customer",
        "branch",
        "source",
        "status",
        "net_amount",
    )
    list_filter = ("status", "source", "branch")
    search_fields = ("customer__full_name", "customer__phone", "external_reference")
    date_hierarchy = "scheduled_start"
    inlines = [BookingServiceInline, BookingChangeInline]


class TimingEventInline(admin.TabularInline):
    model = TimingEvent
    extra = 0
    readonly_fields = ("event_type", "occurred_at", "actor", "metadata")
    can_delete = False


@admin.register(BookingService)
class BookingServiceAdmin(admin.ModelAdmin):
    list_display = (
        "booking",
        "vendor_service",
        "professional",
        "status",
        "expected_duration_minutes",
        "anomaly_flagged",
        "excluded_from_analytics",
    )
    list_filter = ("status", "is_addon", "anomaly_flagged", "excluded_from_analytics")
    inlines = [TimingEventInline]


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("full_name", "phone", "organization", "advance_payment_required")
    list_filter = ("advance_payment_required",)
    search_fields = ("full_name", "phone", "platform_customer_id")


@admin.register(AdditionalServiceRequest)
class AdditionalServiceRequestAdmin(admin.ModelAdmin):
    list_display = ("booking", "vendor_service", "professional", "state", "price")
    list_filter = ("state",)
