from django.contrib import admin

from apps.catalog.models import (
    MasterService,
    MasterServiceCategory,
    Offer,
    ServicePriceOverride,
    VendorService,
)


@admin.register(MasterServiceCategory)
class MasterServiceCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "name_bn", "display_order", "is_active")
    list_editable = ("display_order", "is_active")


@admin.register(MasterService)
class MasterServiceAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "default_duration_minutes", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("name", "name_bn")


@admin.register(VendorService)
class VendorServiceAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "organization",
        "base_price",
        "expected_duration_minutes",
        "approval_status",
        "is_active",
    )
    list_filter = ("approval_status", "is_active")
    search_fields = ("name", "organization__legal_name")
    filter_horizontal = ("branches",)


@admin.register(ServicePriceOverride)
class ServicePriceOverrideAdmin(admin.ModelAdmin):
    list_display = ("vendor_service", "branch", "professional", "price", "duration_minutes")


@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "organization",
        "offer_type",
        "value",
        "starts_at",
        "ends_at",
        "is_active",
        "suspended_by_glowhaat",
    )
    list_filter = ("offer_type", "is_active", "suspended_by_glowhaat")
    filter_horizontal = ("services", "branches")
