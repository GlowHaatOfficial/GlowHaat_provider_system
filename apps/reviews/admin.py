from django.contrib import admin

from apps.reviews.models import (
    Complaint,
    Review,
    ReviewLine,
    SupportTicket,
    TicketMessage,
)


class ReviewLineInline(admin.TabularInline):
    model = ReviewLine
    extra = 0


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ("created_at", "organization", "branch", "rating", "is_published")
    list_filter = ("rating", "is_published", "branch")
    inlines = [ReviewLineInline]


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = (
        "raised_at",
        "organization",
        "branch",
        "complaint_type",
        "status",
        "within_window",
        "refund_amount",
    )
    list_filter = ("complaint_type", "status", "within_window")
    search_fields = ("description", "outcome")


class TicketMessageInline(admin.TabularInline):
    model = TicketMessage
    extra = 0


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    list_display = ("created_at", "subject", "organization", "category", "status", "priority")
    list_filter = ("status", "category", "priority")
    search_fields = ("subject", "description")
    inlines = [TicketMessageInline]
