from django.contrib import admin

from apps.reliability.models import (
    CustomerScoreSnapshot,
    ImprovementSuggestion,
    PenaltyPoint,
    ScoreExclusion,
    VendorScoreSnapshot,
)


@admin.register(PenaltyPoint)
class PenaltyPointAdmin(admin.ModelAdmin):
    list_display = (
        "occurred_at",
        "organization",
        "branch",
        "professional",
        "incident",
        "points",
        "is_excluded",
    )
    list_filter = ("incident", "is_excluded")
    search_fields = ("organization__legal_name", "reason")


@admin.register(VendorScoreSnapshot)
class VendorScoreSnapshotAdmin(admin.ModelAdmin):
    list_display = ("created_at", "organization", "branch", "score", "band", "eligible_bookings")
    list_filter = ("band",)


@admin.register(CustomerScoreSnapshot)
class CustomerScoreSnapshotAdmin(admin.ModelAdmin):
    list_display = ("created_at", "customer", "score", "band", "responsible_bookings")
    list_filter = ("band",)


@admin.register(ScoreExclusion)
class ScoreExclusionAdmin(admin.ModelAdmin):
    list_display = ("side", "booking", "approved_by", "created_at")
    list_filter = ("side",)


@admin.register(ImprovementSuggestion)
class ImprovementSuggestionAdmin(admin.ModelAdmin):
    list_display = ("organization", "branch", "code", "is_resolved", "created_at")
    list_filter = ("code", "is_resolved")
