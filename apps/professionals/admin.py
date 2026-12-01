from django.contrib import admin

from apps.professionals.models import (
    AssignmentDecision,
    AvailabilityException,
    AvailabilityRule,
    BlockedPeriod,
    Professional,
    ProfessionalService,
)


class ProfessionalServiceInline(admin.TabularInline):
    model = ProfessionalService
    extra = 0
    autocomplete_fields = ("vendor_service",)


class AvailabilityRuleInline(admin.TabularInline):
    model = AvailabilityRule
    extra = 0


@admin.register(Professional)
class ProfessionalAdmin(admin.ModelAdmin):
    list_display = ("display_name", "organization", "branch", "specialization", "is_active")
    list_filter = ("is_active", "branch")
    search_fields = ("display_name", "specialization", "organization__legal_name")
    inlines = [ProfessionalServiceInline, AvailabilityRuleInline]


@admin.register(AvailabilityException)
class AvailabilityExceptionAdmin(admin.ModelAdmin):
    list_display = ("professional", "date", "start_time", "end_time", "is_available")
    list_filter = ("is_available", "date")


@admin.register(BlockedPeriod)
class BlockedPeriodAdmin(admin.ModelAdmin):
    list_display = ("professional", "starts_at", "ends_at", "reason")


@admin.register(AssignmentDecision)
class AssignmentDecisionAdmin(admin.ModelAdmin):
    list_display = ("professional", "method", "pool", "created_at")
    list_filter = ("method", "pool")
