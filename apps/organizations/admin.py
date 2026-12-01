from django.contrib import admin

from apps.organizations.models import (
    Branch,
    OnboardingEvent,
    Restriction,
    SettlementAccount,
    VendorOrganization,
    VerificationDocument,
)


class BranchInline(admin.TabularInline):
    model = Branch
    extra = 0
    fields = ("name", "status", "city", "is_primary")
    show_change_link = True


@admin.register(VendorOrganization)
class VendorOrganizationAdmin(admin.ModelAdmin):
    list_display = (
        "legal_name",
        "vendor_type",
        "onboarding_status",
        "reliability_band",
        "activated_at",
    )
    list_filter = ("vendor_type", "onboarding_status", "reliability_band", "waiver_eligible")
    search_fields = ("legal_name", "display_name", "contact_phone", "contact_email")
    inlines = [BranchInline]


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "status", "city", "approved_at")
    list_filter = ("status", "city")
    search_fields = ("name", "organization__legal_name")


@admin.register(VerificationDocument)
class VerificationDocumentAdmin(admin.ModelAdmin):
    list_display = ("organization", "document_type", "status", "expires_on")
    list_filter = ("document_type", "status")


@admin.register(SettlementAccount)
class SettlementAccountAdmin(admin.ModelAdmin):
    list_display = ("organization", "account_type", "account_name", "is_approved")
    list_filter = ("account_type", "is_approved")


@admin.register(Restriction)
class RestrictionAdmin(admin.ModelAdmin):
    list_display = ("organization", "branch", "restriction_type", "created_at", "lifted_at")
    list_filter = ("restriction_type",)


@admin.register(OnboardingEvent)
class OnboardingEventAdmin(admin.ModelAdmin):
    list_display = ("organization", "from_status", "to_status", "created_at")
    list_filter = ("to_status",)
